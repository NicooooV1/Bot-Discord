"""#vpn — état du VPN WireGuard du R820 (wg-vpn, pairs nomades) et du tunnel CT140 → Freebox
des parents (wg-parents, demande Nico 26/12/2026).

Demande Nico 2026-08-30 : « obtenir les informations VPN sur le bot Discord, un salon dédié :
état de chaque connexion, ping, latence et utilisation, un maximum d'information ».

CONTEXTE (règle Nico du même jour) : TOUS les VPN se terminent en priorité sur le WireGuard
du R820 (`wg-vpn` udp/39671 pour les pairs nomades Pierre + PC de Nico ; le site-à-site
Aveyron `wg-avy` est COUPÉ depuis le 20/12/2026, demande Nico). Depuis le 13/12/2026, le VPN du MikroTik (wg0 + bascule
netwatch) est SUPPRIMÉ : le R820 est le SEUL point d'entrée, il n'y a plus de « secours ».
Le MikroTik n'est plus lu que pour l'IP WAN (`/ip cloud`).

CE QUE FAIT CE COG
  - toutes les `VPN_POLL_SECONDS` (60 s), exécute `VPN_STATUS_CMD` (= `/usr/local/sbin/vpn-status`)
    SUR L'HYPERVISEUR via la clé SSH restreinte du bot (`core.nodeshell.run_readonly`). Le
    script y lit `wg show … dump` (R820) et interroge le MikroTik en SSH avec le mot de passe
    `/root/.mt_pw` qui NE QUITTE JAMAIS l'hyperviseur (CT106 ne le voit pas, son pare-feu
    `106.fw` n'autorise d'ailleurs pas 10.3.0.1) ;
  - tient à jour UN message épinglé dans #vpn (🔒 Lock R820, décision finale Nico 2026-08-30) : mode, chaque pair (connecté /
    dernier handshake / jamais vu), endpoint, ping min/moy/max + perte, volumes rx/tx cumulés
    et débit instantané (delta entre deux relevés), IP WAN et cohérence DNS `nicov1.fr` ;
  - poste dans #logs-vpn (🔒 Lock R820 — le VPN est un service du R820) un ÉVÉNEMENT à chaque transition : pair qui se connecte / dont le
    handshake devient ancien, changement d'endpoint, wg-vpn absent, DNS ≠ WAN ;
  - relaie dans #alertes (edge-trigger + snooze) : DNS public ≠ IP WAN ;
  - `/vpn` : le même tableau à la demande (éphémère).

CE QUE CE COG NE FAIT PAS
  - il ne modifie RIEN (ni pairs, ni bascule) : lecture seule, pas de bouton ;
  - il ne conclut jamais « VPN down » d'un échec SSH : dans ce cas le tableau affiche
    « lecture impossible » et garde le dernier état connu (« le bot réel dans ses mots ») ;
  - un handshake absent n'est pas « déconnecté » : WireGuard ne connaît pas la notion de
    session. On écrit « dernier handshake il y a … » ou « jamais vu depuis le démarrage de
    l'interface » (compteurs remis à zéro à chaque `wg-quick up`).

PIÈGES CONNUS
  - le dump `wg` contient la clé privée en 1re colonne de la ligne d'interface : `vpn-status`
    ne la lit jamais (il n'exporte que 8 caractères de clé publique) ;
  - après `systemctl restart wg-quick@wg-vpn`, tous les compteurs R820 retombent à 0 : le
    débit calculé serait négatif → ignoré (delta < 0 = « compteurs réinitialisés »).
"""
import json
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..core import channels
from ..core import format as fmt
from ..core.nodeshell import run_readonly
from ..core.permissions import admin_check
from ..core.ui import pin_edit
from ..views.alertaction import alert_snoozed

log = logging.getLogger("discord-bot.vpn")

# Au-delà, on n'écrit plus « connecté » : WireGuard renégocie toutes les ~2 min quand du
# trafic passe (REKEY_AFTER_TIME 120 s) ; 3 min sans handshake = plus de trafic (observé,
# c'est aussi le seuil que `vpn-status` applique à `connected`).
CONNECTED_S = 180
IFACES = ("wg-vpn", "wg-parents")  # wg-avy (Aveyron) coupé le 20/12/2026
TELE = {"parents": "📺 Télé : Internet par la Freebox des parents",
        "bbox": "📺 Télé : Internet par la Bbox (repli)"}


# ============================================================ fonctions pures (testées)
def _safe(s, n=80):
    """Texte venu du réseau (nom de pair, endpoint) : pas de backtick, pas de saut de ligne, borné."""
    s = str(s or "").replace("`", "'").replace("\n", " ").replace("\r", "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def parse_status(raw):
    """Sortie de `vpn-status` -> dict, ou None si vide / illisible (= lecture impossible)."""
    if not raw or not raw.strip():
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(d, dict) or "wg-vpn" not in d:
        return None
    return d


def peer_key(iface, p):
    return f"{iface}/{p.get('name') or p.get('pubkey_short') or '?'}"


def peers(data, iface):
    sec = (data or {}).get(iface) or {}
    return list(sec.get("peers") or []) if sec.get("present") else []


def rates(prev, cur):
    """Débits rx/tx (octets/s) par pair entre deux relevés ; None si pas de relevé précédent
    ou compteurs réinitialisés (delta négatif, ex. restart de l'interface)."""
    out = {}
    if not prev or not cur:
        return out
    dt = (cur.get("ts") or 0) - (prev.get("ts") or 0)
    if dt <= 0:
        return out
    before = {peer_key(i, p): p for i in IFACES for p in peers(prev, i)}
    for i in IFACES:
        for p in peers(cur, i):
            b = before.get(peer_key(i, p))
            if not b:
                continue
            drx, dtx = p["rx_bytes"] - b["rx_bytes"], p["tx_bytes"] - b["tx_bytes"]
            if drx < 0 or dtx < 0:
                out[peer_key(i, p)] = None  # compteurs remis à zéro
            else:
                out[peer_key(i, p)] = (drx / dt, dtx / dt)
    return out


def peer_state(p):
    """('🟢'|'🟠'|'⚪', libellé) selon l'âge du dernier handshake."""
    age = p.get("handshake_age_s")
    if age is None:
        return "⚪", "jamais vu depuis le démarrage de l'interface"
    if age < CONNECTED_S:
        return "🟢", f"connecté · handshake il y a {age} s"
    return "🟠", f"dernier handshake il y a {fmt.humanize_duration(age)}"


def _ping_txt(pg):
    if not pg:
        return "ping non mesuré"
    if pg.get("loss_pct", 100) >= 100 or pg.get("avg_ms") is None:
        return "ping : aucune réponse"
    return (f"ping {pg['avg_ms']:.0f} ms (min {pg['min_ms']:.0f} / max {pg['max_ms']:.0f}"
            + (f", {pg['loss_pct']} % perte" if pg.get("loss_pct") else "") + ")")


def peer_line(iface, p, rate):
    """Une ligne de tableau pour un pair R820."""
    emoji, st = peer_state(p)
    parts = [f"{emoji} **{_safe(p.get('name'), 24)}** `{_safe(p.get('tunnel_ip') or p.get('allowed_ips'), 40)}` — {st}"]
    if p.get("endpoint"):
        parts.append(f"endpoint `{_safe(p['endpoint'], 40)}`")
    if p.get("handshake_age_s") is not None:
        parts.append(_ping_txt(p.get("ping")))
        parts.append(f"↓ {fmt.humanize_bytes(p.get('rx_bytes', 0))} ↑ {fmt.humanize_bytes(p.get('tx_bytes', 0))}")
        if rate:
            parts.append(f"débit ↓ {fmt.humanize_rate(rate[0])} ↑ {fmt.humanize_rate(rate[1])}")
        elif rate is None and p.get("rx_bytes"):
            pass  # pas de relevé précédent : on n'invente pas de débit
    return " · ".join(parts)


def mode_of(data):
    return (data or {}).get("mode") or "inconnu"


def alerts_from(data):
    """Niveaux d'alerte (#alertes) déduits d'un relevé : clé -> 'warn' | 'crit' | None."""
    if not data:
        return {}
    out = {"vpn_dns_wan": "warn" if data.get("dns_matches_wan") is False else None}
    if data.get("wg-parents"):  # absent = CT140 illisible : ni alerte, ni faux « résolu »
        out["vpn_parents"] = None if any(p.get("connected") for p in peers(data, "wg-parents")) else "warn"
    return out


def snapshot(data, prev=None):
    """Résumé persistable servant à détecter les transitions (événements #vpn)."""
    snap = {"mode": mode_of(data), "dns_ok": data.get("dns_matches_wan"), "peers": {}}
    for i in IFACES:
        for p in peers(data, i):
            snap["peers"][peer_key(i, p)] = {"on": bool(p.get("connected")), "endpoint": p.get("endpoint"),
                                             "name": p.get("name")}
    # Tunnel des parents illisible ou absent : garder l'ancien état, sinon « nouveau pair » à son retour.
    for k, p in ((prev or {}).get("peers") or {}).items():
        if k.startswith("wg-parents/"):
            snap["peers"].setdefault(k, p)
    snap["tele"] = (data.get("wg-parents") or {}).get("tele") or (prev or {}).get("tele")
    return snap


def events(prev, cur):
    """Transitions entre deux snapshots -> lignes à poster dans #vpn (jamais au 1er relevé)."""
    if not prev:
        return []
    out = []
    if prev.get("mode") != cur.get("mode"):
        if cur["mode"] == "primaire":
            out.append("🟢 `wg-vpn` de nouveau présent sur le R820.")
        else:
            out.append("🔴 `wg-vpn` **absent** sur le R820 : plus de VPN nomade (pas de secours).")
    if prev.get("dns_ok") is not False and cur.get("dns_ok") is False:
        out.append("⚠️ `nicov1.fr` (DNS public) ≠ IP WAN de la Bbox : les clients nomades ne trouveront plus le serveur.")
    elif prev.get("dns_ok") is False and cur.get("dns_ok"):
        out.append("✅ `nicov1.fr` pointe à nouveau sur l'IP WAN.")
    if cur.get("tele") in TELE and prev.get("tele") != cur["tele"]:
        out.append(TELE[cur["tele"]] + ".")
    for k, c in cur.get("peers", {}).items():
        p = prev.get("peers", {}).get(k)
        name, iface = c.get("name") or k, k.split("/")[0]
        if p is None:
            out.append(f"🆕 Nouveau pair **{_safe(name)}** sur `{iface}`.")
            continue
        if not p["on"] and c["on"]:
            out.append(f"🟢 **{_safe(name)}** connecté sur `{iface}`" + (f" depuis `{_safe(c['endpoint'], 40)}`" if c.get("endpoint") else "") + ".")
        elif p["on"] and not c["on"]:
            out.append(f"🟠 **{_safe(name)}** : plus de handshake depuis {CONNECTED_S // 60} min sur `{iface}` (session terminée ou inactive).")
        elif c["on"] and p.get("endpoint") and c.get("endpoint") and p["endpoint"] != c["endpoint"]:
            out.append(f"🔁 **{_safe(name)}** a changé d'endpoint : `{_safe(p['endpoint'], 40)}` → `{_safe(c['endpoint'], 40)}`.")
    return out


def build_embed(data, rate_map, *, poll_s, stale=None):
    """Tableau #vpn. `stale` = (âge en s, erreur) si le dernier relevé a échoué."""
    mode = mode_of(data)
    if mode == "primaire":
        color, mt_txt = fmt.GREEN, "🟢 **PRIMAIRE** — le VPN se termine sur le R820 (`wg-vpn`), le routeur CT140 relaie udp/39671."
    else:
        color, mt_txt = fmt.GREY, "⚪ mode **indéterminé** (`wg-vpn` absent sur le R820)."
    emb = discord.Embed(title=f"🛡️ VPN WireGuard — mode {mode.upper()}", color=color)
    mt = data.get("mikrotik") or {}
    lines = [mt_txt]
    if data.get("public_dns_nicov1") or mt.get("wan_ip"):
        ok = data.get("dns_matches_wan")
        lines.append(f"🌐 IP WAN `{_safe(mt.get('wan_ip') or '?', 20)}` · `nicov1.fr` → `{_safe(data.get('public_dns_nicov1') or 'non résolu', 20)}` "
                     + ("✅" if ok else ("⚠️ **différent**" if ok is False else "")))
    if stale:
        lines.append(f"⚠️ **Lecture impossible** depuis {fmt.humanize_duration(stale[0])} ({_safe(stale[1], 60)}) — état ci-dessous = dernier relevé réussi.")
    emb.description = "\n".join(lines)

    for iface, port_lbl in (("wg-vpn", "🧭"), ("wg-parents", "🏡")):
        if iface == "wg-parents" and not data.get(iface):
            if iface in data:
                emb.add_field(name=f"{port_lbl} {iface}", value="⚠️ lecture de CT140 impossible", inline=False)
            continue
        sec = data.get(iface) or {}
        if not sec.get("present"):
            where = "CT140" if iface == "wg-parents" else "le R820"
            emb.add_field(name=f"{port_lbl} {iface}", value=f"interface absente sur {where}", inline=False)
            continue
        rows = [peer_line(iface, p, rate_map.get(peer_key(iface, p))) for p in sec.get("peers") or []]
        if sec.get("tele") in TELE:
            rows.append(TELE[sec["tele"]])
        n_on = sum(1 for p in sec.get("peers") or [] if p.get("connected"))
        emb.add_field(name=f"{port_lbl} {sec.get('label', iface)} — `{iface}` udp/{sec.get('listen_port')} · {n_on}/{len(sec.get('peers') or [])} connecté(s)",
                      value=("\n".join(rows) or "aucun pair")[:1024], inline=False)

    ts = data.get("ts")
    when = time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "?"
    emb.set_footer(text=f"Relevé {when} en {data.get('duration_s', '?')} s · toutes les {poll_s} s via SSH hyperviseur (vpn-status) · "
                        f"ping = 3 échos depuis le R820 · « connecté » = handshake < {CONNECTED_S} s")
    return emb



# ============================================================ cog
class Vpn(commands.Cog):
    """#vpn (Lock R820) : tableau épinglé ; #logs-vpn (Lock R820) : événements ; #alertes ; /vpn."""

    def __init__(self, bot):
        self.bot = bot
        self._alerts = bot.state.ns("vpn")
        self._last = None          # dernier relevé réussi
        self._last_ok_ts = None
        self._prev_for_rate = None
        self.last_error = None
        self._warned_no_channel = False

    async def cog_load(self):
        if not self.bot.cfg.vpn_enabled:
            log.warning("vpn: VPN_ENABLED=false, cog inactif")
            return
        self.poll.change_interval(seconds=self.bot.cfg.vpn_poll_seconds)
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    # ------------------------------------------------------------ collecte
    async def _collect(self):
        cfg = self.bot.cfg
        try:
            raw = await run_readonly(cfg, cfg.vpn_status_cmd, timeout=45)
        except Exception as e:  # noqa: BLE001 — SSH KO ≠ VPN KO
            self.last_error = f"SSH hyperviseur : {e}"
            log.warning("vpn: lecture impossible: %s", e)
            return None
        data = parse_status(raw)
        if data is None:
            self.last_error = "sortie de vpn-status vide ou illisible"
            log.warning("vpn: %s", self.last_error)
            return None
        self.last_error = None
        return data

    # ------------------------------------------------------------ salon
    async def _channel(self, cid, what):
        if not cid:
            return None
        ch = self.bot.get_channel(cid)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(cid)
            except Exception as e:  # noqa: BLE001
                log.warning("vpn: salon %s (%s) injoignable: %s", cid, what, e)
                return None
        return ch

    async def _managed_channel(self, name, state_key, category_fn, topic, why):
        """Salon géré par le cog dans SA catégorie (jamais hors catégorie — règle 2026-08-11).

        Décision finale Nico 2026-08-30 (soir) : `#vpn` (tableau) ET `#logs-vpn` (journal)
        vivent tous deux en « 🔒 Lock R820 ». Un salon retrouvé dans une autre
        catégorie (les deux ont déjà déménagé plusieurs fois) est RANGÉ dans la bonne via
        `edit(category=…, sync_permissions=True)` (héritage des overwrites, jamais
        `overwrites=`)."""
        gid = getattr(self.bot.cfg, "guild_id", None)
        guild = self.bot.get_guild(gid) if gid else None
        if guild is None:
            return None
        info = self.bot.state.get(state_key) or {}
        ch = guild.get_channel(info["channel"]) if info.get("channel") else None
        if ch is None and state_key == "vpn_msg" and self.bot.cfg.vpn_channel_id:
            ch = guild.get_channel(self.bot.cfg.vpn_channel_id)
        cat = category_fn(self.bot, guild)
        if ch is None:
            ch = await channels.ensure_channel(self.bot, guild, name, cat, topic=topic,
                                               reason="salon VPN WireGuard (demande Nico 2026-08-30)")
            if ch is None:
                if not self._warned_no_channel:
                    log.warning("vpn: #%s non créé (catégorie absente) — réessai au prochain cycle", name)
                    self._warned_no_channel = True
                return None
        if cat is not None and ch.category_id != cat.id:
            try:
                await ch.edit(category=cat, sync_permissions=True,
                              reason="règle Nico 2026-08-30 : #vpn en Supervision")
                log.info("vpn: #%s rangé dans « %s »", ch.name, cat.name)
            except discord.HTTPException as e:
                log.warning("vpn: impossible de ranger #%s dans « %s »: %s", ch.name, cat.name, e)
        else:
            await channels.seal_if_public(self.bot, ch, cat, why=why)
        if info.get("channel") != ch.id:
            info["channel"] = ch.id
            self.bot.state.set(state_key, info)
        return ch

    async def _vpn_channel(self):
        """#vpn (tableau épinglé) — 🔒 Lock R820 (décision finale Nico 2026-08-30 soir)."""
        return await self._managed_channel(
            "vpn", "vpn_msg", channels.lock_category,
            "🛡️ VPN WireGuard : tableau épinglé (pairs nomades wg-vpn, "
            "R820 seul). Événements dans #logs-vpn. Lecture seule.",
            "état des VPN")

    async def _logs_channel(self):
        """#logs-vpn (événements) — « 🔒 Lock R820 ».

        Règle Nico 2026-08-30 (précisée en 3 temps) : le VPN est un service DU R820, donc son
        journal va dans « 🔒 Lock R820 » comme #ptero-logs ; seuls les journaux transverses à
        tous les serveurs (ex. #logs-2fa, journaux Discord) vont dans « 🗄️ Archive ».
        Permissions héritées de la catégorie (jamais d'`overwrites=`)."""
        return await self._managed_channel(
            "logs-vpn", "vpn_logs", channels.lock_category,
            "🛡️ Événements VPN WireGuard : connexions / fins de session des pairs, changements "
            "d'endpoint, wg-vpn absent, DNS ≠ WAN. Tableau dans #vpn.",
            "endpoints publics des pairs VPN")

    async def _publish(self, data, rate_map, stale=None):
        ch = await self._vpn_channel()
        if ch is None:
            return
        emb = build_embed(data, rate_map, poll_s=self.bot.cfg.vpn_poll_seconds, stale=stale)
        info = self.bot.state.get("vpn_msg") or {}
        _msg, mid = await pin_edit(ch, emb, message_id=info.get("message"), label="#vpn", log=log)
        if mid and mid != info.get("message"):
            info["message"] = mid
            self.bot.state.set("vpn_msg", info)

    async def _post_events(self, lines):
        if not lines:
            return
        ch = await self._logs_channel()
        if ch is None:
            return
        chunk = ""
        for ln in lines:
            if len(chunk) + len(ln) + 1 > 1900:
                await ch.send(chunk, allowed_mentions=discord.AllowedMentions.none())
                chunk = ""
            chunk += ln + "\n"
        if chunk:
            await ch.send(chunk, allowed_mentions=discord.AllowedMentions.none())

    # ------------------------------------------------------------ alertes (#alertes)
    async def _fire(self, key, level, title, desc):
        prev = self._alerts.level(key)
        if level and level != prev:
            if alert_snoozed(self.bot.state, key):
                return
            ch = await self._channel(self.bot.cfg.alert_channel_id, "#alertes")
            if ch is None:
                return
            emb = discord.Embed(title=title, description=desc,
                                color=fmt.RED if level == "crit" else fmt.YELLOW)
            emb.set_footer(text=f"alerte: {key} [{level}]")
            await ch.send(embed=emb, allowed_mentions=discord.AllowedMentions.none())
            self._alerts.set_level(key, level)
        elif not level and prev:
            ch = await self._channel(self.bot.cfg.alert_channel_id, "#alertes")
            if ch is not None and not alert_snoozed(self.bot.state, key):
                await ch.send(embed=discord.Embed(
                    title=f"✅ Résolu — {title}",
                    description="Condition disparue au dernier relevé.", color=fmt.GREEN))
            self._alerts.clear(key)

    ALERT_TEXT = {
        "vpn_dns_wan": ("⚠️ nicov1.fr ≠ IP WAN",
                        "Le DNS public ne pointe plus sur l'IP WAN de la Bbox : les clients nomades "
                        "(endpoint `nicov1.fr:39671`) ne trouveront plus le serveur. DynHost / IP Bbox à vérifier."),
        "vpn_parents": ("⚠️ Tunnel vers les parents coupé",
                        "Plus de handshake récent avec la Freebox des parents (`wg-parents`, CT140) : leur réseau "
                        "(10.3.88.x) est injoignable. Box, Internet ou serveur VPN de la Freebox à vérifier."),
    }

    # ------------------------------------------------------------ boucle
    @tasks.loop(seconds=60)
    async def poll(self):
        data = await self._collect()
        if data is None:
            if self._last is not None:
                age = int(time.time() - (self._last_ok_ts or time.time()))
                await self._publish(self._last, {}, stale=(age, self.last_error or "?"))
            return
        rate_map = rates(self._prev_for_rate, data)
        prev_snap = self.bot.state.get("vpn_snap")
        snap = snapshot(data, prev_snap)
        await self._publish(data, rate_map)
        if self.bot.cfg.vpn_events:
            await self._logs_channel()  # le salon existe même sans événement (Nico veut le voir)
            await self._post_events(events(prev_snap, snap))
        self.bot.state.set("vpn_snap", snap)
        for key, level in alerts_from(data).items():
            title, desc = self.ALERT_TEXT[key]
            await self._fire(key, level, title, desc)
        self._prev_for_rate, self._last, self._last_ok_ts = data, data, time.time()

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------ commande
    @app_commands.command(name="vpn", description="État des VPN WireGuard du R820.")
    @admin_check(require_admin_channel=False, cap="services")
    async def vpn_cmd(self, itx: discord.Interaction):
        if not self.bot.cfg.vpn_enabled:
            await itx.response.send_message("Cog VPN désactivé (`VPN_ENABLED=false`).", ephemeral=True)
            return
        await itx.response.defer(ephemeral=True, thinking=True)
        data = await self._collect()
        if data is None:
            if self._last is None:
                await itx.followup.send(f"❌ Lecture impossible : {_safe(self.last_error, 120)}", ephemeral=True)
                return
            age = int(time.time() - (self._last_ok_ts or time.time()))
            emb = build_embed(self._last, {}, poll_s=self.bot.cfg.vpn_poll_seconds, stale=(age, self.last_error or "?"))
        else:
            emb = build_embed(data, rates(self._prev_for_rate, data), poll_s=self.bot.cfg.vpn_poll_seconds)
        await itx.followup.send(embed=emb, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Vpn(bot))
