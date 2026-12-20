"""PC de Nico (Windows, 10.3.10.10, port C de la carte 10G) dans #materiel et #reseau.

Demande Nico 2026-12-18 : « que le bot discord puisse récupérer les infos [du PC] … lorsque
le pc est éteint, notifier qu'il est éteint mais noter les dernières informations collectées
sur le message ».

CE QUE FAIT CE COG
  - toutes les `PC_POLL_SECONDS` (30 s ; bouton 🔄 = tout de suite), exécute `PC_STATUS_CMD` (= `/usr/local/sbin/pc-status`)
    SUR L'HYPERVISEUR par `run_readonly` (même voie que vpn-status). Le script y joint le PC
    avec une clé SSH DÉDIÉE que Windows limite (command=) à un script de lecture seule ;
  - tient à jour UN message épinglé « 🖥️ PC de Nico » dans #materiel (système, CPU, RAM, GPU,
    SSD, mises à jour) et UN dans #reseau (carte X520, lien PCIe, ping, port C du R820), à côté
    du message épinglé du R820 (stockage séparé : state["pc_msgs"], jamais prov["pins"]) ;
  - PC éteint : le message le DIT (titre « ⚫ éteint », gris) et garde les DERNIÈRES infos
    relevées, datées. Le dernier relevé est conservé sur l'hôte (/var/lib/pc-status/dernier.json),
    il survit donc aux redémarrages du bot.

CE QU'IL NE FAIT PAS
  - aucune autre action sur le PC que les boutons « 🔌 Éteindre » (20/12, confirmation, clé admin
    de l'hyperviseur via `pc-status --eteindre`) et « ⚡ Allumer le PC » de #materiel (19/12) :
    paquet Wake-on-LAN (diffusion UDP 10.3.10.255:9, règle dédiée dans 106.fw) vers la prise
    2.5G Realtek de la carte mère, réservé au rôle **O** de R820 (+ 2FA) ;
  - un échec bot → hyperviseur n'est PAS « PC éteint » : le message garde le dernier état
    affiché avec la mention « relevé impossible » (règle « le bot réel dans ses mots ») ;
  - pas d'alerte #alertes : c'est un poste de travail, éteint la plupart du temps la nuit.

PC2 (PC-Nico, 10.3.10.11, derrière le MikroTik) : même cog, même affichage, sous-classe `Pc2`
(`pc-status --pc2`, ses propres messages épinglés et custom_id). Demande Nico 2026-12-20.
"""
import json
import logging
import asyncio
import re
import socket
import time

from discord.ext import commands, tasks
import discord

from ..core import format as fmt
from ..core.nodeshell import run_readonly
from ..core.gates import GatedView
from ..core.permissions import is_breakglass, log_refusal, tier_of
from ..core.ui import pin_edit
from ..views.confirm import ConfirmView

WOL_MAC = "d8:43:ae:67:25:7b"        # Realtek 2.5G de la carte mère (la X520 n'a pas de WoL)
WOL_DEST = ("10.3.10.255", 9)


def magic_packet(mac):
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


class PcView(GatedView):
    """Boutons du message « PC de Nico » (Nico 19/12) :
      🔄 Rafraîchir — porte « read » (+ 2FA), relevé immédiat ; dans #materiel ET #reseau ;
      ⚡ Allumer le PC — rôle **O** de R820 SEUL (ou break-glass), #materiel seulement ;
      🔌 Éteindre le PC — idem + confirmation (Nico 20/12), `pc-status --eteindre` sur l'hyperviseur."""
    gate = "read"

    def __init__(self, cog, wake=True):
        super().__init__(timeout=None)
        self.cog = cog
        self.refresh.custom_id = f"{cog.prefixe}:refresh"  # un jeu d'identifiants par PC
        self.wake.custom_id = f"{cog.prefixe}:wake"
        self.shutdown.custom_id = f"{cog.prefixe}:shutdown"
        if not wake:
            self.remove_item(self.wake)
            self.remove_item(self.shutdown)

    async def interaction_check(self, itx) -> bool:
        cfg = itx.client.cfg
        if (getattr(itx, "data", None) or {}).get("custom_id") in (self.wake.custom_id, self.shutdown.custom_id) \
                and not (is_breakglass(cfg, itx) or tier_of(cfg, itx, None) == "O"):
            log_refusal(itx, "role", "PcView: rôle O R820 requis pour allumer/éteindre")
            await itx.response.send_message("🔒 Réservé au rôle **O** de R820.", ephemeral=True)
            return False
        return await super().interaction_check(itx)

    @discord.ui.button(label="Rafraîchir", emoji="🔄", style=discord.ButtonStyle.secondary,
                       custom_id="pc:refresh")
    async def refresh(self, itx, _button):
        await itx.response.defer(ephemeral=True, thinking=True)
        ok = await self.cog.refresh_now()
        await itx.followup.send("🔄 Relevé à jour (mises à jour comprises)." if ok else
                                f"⚠️ Relevé impossible : {self.cog.last_error or '?'}", ephemeral=True)

    @discord.ui.button(label="Allumer le PC", emoji="⚡", style=discord.ButtonStyle.success,
                       custom_id="pc:wake")
    async def wake(self, itx, _button):
        if (self.cog._last or {}).get("etat") == "allume":
            await itx.response.send_message("Le PC est déjà allumé.", ephemeral=True)
            return
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as so:
                so.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                so.sendto(magic_packet(self.cog.wol_mac), WOL_DEST)
        except OSError as e:
            log.warning("pc: envoi WoL impossible: %s", e)
            await itx.response.send_message(f"❌ Envoi impossible : {e}", ephemeral=True)
            return
        log.info("%s: réveil (WoL) demandé par %s (%s)", self.cog.prefixe, itx.user, itx.user.id)
        await itx.response.send_message(
            self.cog.wol_message, ephemeral=True)

    @discord.ui.button(label="Éteindre le PC", emoji="🔌", style=discord.ButtonStyle.danger,
                       custom_id="pc:shutdown")
    async def shutdown(self, itx, _button):
        if (self.cog._last or {}).get("etat") == "eteint":
            await itx.response.send_message("Le PC est déjà éteint.", ephemeral=True)
            return
        cv = ConfirmView(itx.user.id)
        await itx.response.send_message(
            f"🔌 Éteindre **{self.cog.titre}** maintenant ? Arrêt forcé : le travail non enregistré "
            "et une partie en cours sont perdus.", view=cv, ephemeral=True)
        cv.message = await itx.original_response()
        await cv.wait()
        if not cv.value:
            await itx.followup.send("Annulé.", ephemeral=True)
            return
        who = f"{itx.user}({itx.user.id})"
        try:
            raw = await run_readonly(itx.client.cfg, self.cog.bot.cfg.pc_status_cmd + self.cog.option + " --eteindre",
                                     timeout=40)
            r = json.loads(raw.strip().splitlines()[-1])
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "erreur": f"hyperviseur : {e}"}
        log.info("%s: extinction demandée par %s -> %s", self.cog.prefixe, who, r)
        self.cog.bot.audit.record(user=who, action="pc-eteindre", target=self.cog.prefixe,
                                  result="ok" if r.get("ok") else f"échec {r.get('erreur')}")
        await itx.followup.send("🔌 Arrêt envoyé. Le message passera à « ⚫ éteint » au prochain relevé (≤ 30 s)."
                                if r.get("ok") else f"❌ Extinction impossible : `{_s(r.get('erreur'), 200)}`",
                                ephemeral=True)


log = logging.getLogger("discord-bot.pc")

TITRE = "🖥️ PC de Nico"


# ============================================================ fonctions pures (testées)
def _s(x, n=60):
    """Texte venu du PC : pas de backtick ni de saut de ligne, borné."""
    x = str(x if x is not None else "").replace("`", "'").replace("\n", " ").replace("\r", "").strip()
    return x if len(x) <= n else x[: n - 1] + "…"


def parse(raw):
    """Sortie de `pc-status` -> dict, ou None si vide/illisible."""
    if not raw or not raw.strip():
        return None
    try:
        d = json.loads(raw.strip().splitlines()[-1])
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("etat") not in ("allume", "eteint", "injoignable"):
        return None
    return d


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def vitesse_prevue(ref):
    """Vitesse nominale d'une barrette Kingston FURY d'après sa référence (KF560C36… = 6000 MT/s).
    Windows ne la donne pas (Speed = vitesse JEDEC) ; None si la référence n'est pas reconnue."""
    m = re.match(r"KF5(\d\d)", ref or "")
    return int(m.group(1)) * 100 if m else None


def _quand(ts, now):
    if not ts:
        return "jamais"
    return f"<t:{int(ts)}:f> (il y a {fmt.humanize_duration(now - int(ts))})"


def entete(res, now, stale=None, nom=TITRE):
    """(titre, couleur, description) selon l'état ; `stale` = (âge s, erreur) si bot → hôte KO."""
    etat, d = res.get("etat"), res.get("dernier")
    if etat == "allume":
        titre, coul, desc = f"{nom} — 🟢 allumé", fmt.GREEN, f"Relevé {_quand(res.get('ts'), now)}."
    elif etat == "eteint":
        titre, coul = f"{nom} — ⚫ éteint", fmt.GREY
        desc = ("**Le PC est éteint** (ni ping ni SSH).\n"
                f"Infos ci-dessous = **dernier relevé**, {_quand(res.get('dernier_ts'), now)}.")
    else:
        titre, coul = f"{nom} — 🟠 injoignable", fmt.ORANGE
        desc = ("Le PC répond au ping mais le relevé SSH échoue "
                f"(`{_s(res.get('erreur'), 120)}`).\n"
                f"Infos ci-dessous = **dernier relevé**, {_quand(res.get('dernier_ts'), now)}.")
    if not d:
        desc += "\nAucun relevé réussi pour l'instant."
    if stale:
        desc += (f"\n⚠️ Relevé impossible depuis {fmt.humanize_duration(stale[0])} "
                 f"(bot → hyperviseur : `{_s(stale[1], 100)}`) : état d'avant affiché.")
    return titre, coul, desc


def alertes_materiel(d):
    out = []
    for b in (d.get("ram") or {}).get("barrettes") or []:
        p = vitesse_prevue(b.get("ref"))
        if p and b.get("conf") and int(b["conf"]) < p:
            out.append(f"RAM à {b['conf']} MT/s au lieu de {p} (profil EXPO désactivé dans le BIOS ?)")
            break
    if (d.get("cpu") or {}).get("virt") is False:
        out.append("Virtualisation (SVM) désactivée dans le BIOS")
    for k in d.get("disques") or []:
        if k.get("sante") not in (None, "Healthy"):
            out.append(f"SSD {_s(k.get('nom'), 30)} : santé {_s(k.get('sante'), 20)}")
    if (d.get("maj") or {}).get("redemarrage"):
        out.append("Redémarrage en attente (Windows Update)")
    return out


def alertes_reseau(d):
    out = []
    r = d.get("reseau") or {}
    if r.get("pcie_lignes") is not None and int(r["pcie_lignes"]) < 4:
        out.append(f"Carte réseau en PCIe x{r['pcie_lignes']} : débit plafonné vers 3 Gb/s (slot du bas = x4)")
    if r.get("vitesse") and "10 Gbps" not in str(r["vitesse"]):
        out.append(f"Lien à {_s(r['vitesse'], 20)} au lieu de 10 Gb/s")
    for h, p in (d.get("ping") or {}).items():
        if p.get("perdus"):
            out.append(f"{p['perdus']}/5 pings perdus vers {h}")
    return out


def _cap(d, t, nom):
    """Valeur d'un capteur LibreHardwareMonitor du relevé (None si absent)."""
    for c in d.get("capteurs") or []:
        if c.get("t") == t and c.get("n") == nom:
            return _num(c.get("v"))
    return None


def champs_materiel(d):
    """[(nom, valeur, inline)] du relevé `d` pour #materiel."""
    f = []
    o, c = d.get("os") or {}, d.get("carte") or {}
    boot = o.get("boot")
    f.append(("Système", f"{_s(o.get('nom'))}\n{_s(o.get('version'))}\n"
              f"BIOS **{_s(c.get('bios'), 20)}** du {_s(c.get('bios_date'), 12)}"
              + (f"\nDémarré <t:{int(boot)}:R>" if boot else ""), True))
    cpu = d.get("cpu") or {}
    tc, pw = _cap(d, "Temperature", "Core (Tctl/Tdie)"), _cap(d, "Power", "Package")
    temp = "Température : capteurs indisponibles" if tc is None else \
        f"Température **{tc:.0f} °C**" + (f" · {pw:.0f} W" if pw is not None else "")
    f.append(("Processeur", f"{_s(cpu.get('nom'))}\n{cpu.get('coeurs', '?')} cœurs / {cpu.get('threads', '?')} threads\n"
              f"Charge {cpu.get('charge', '?')} % · SVM {'✅' if cpu.get('virt') else '❌'}\n{temp}", True))
    ram = d.get("ram") or {}
    tot, libre = ram.get("total_o"), ram.get("libre_o")
    lignes = []
    if tot and libre is not None:
        lignes.append(f"{fmt.humanize_bytes(tot - libre)} / {fmt.humanize_bytes(tot)} ({100 * (tot - libre) / tot:.0f} %)")
    for b in ram.get("barrettes") or []:
        p = vitesse_prevue(b.get("ref"))
        lignes.append(f"{_s(b.get('ref'), 24)} {fmt.humanize_bytes(b.get('o'))} : {b.get('conf', '?')} MT/s"
                      + (f" (prévue {p})" if p else ""))
    f.append(("Mémoire", "\n".join(lignes) or "—", True))
    g = d.get("gpu")
    if g:
        mem = f"{_num(g.get('mem_mo')) or 0:.0f}/{_num(g.get('mem_tot_mo')) or 0:.0f} Mo"
        f.append(("Carte graphique", f"{_s(g.get('nom'))}\n{_num(g.get('temp')) or 0:.0f} °C · charge {_s(g.get('charge'), 5)} % · "
                  f"{_num(g.get('watts')) or 0:.0f} W\nVRAM {mem} · pilote {_s(g.get('pilote'), 12)}"
                  + "".join(f"\n{lib} {v:.0f} °C" for lib, v in (("Point chaud", _cap(d, "Temperature", "GPU Hot Spot")),
                                                               ("Mémoire", _cap(d, "Temperature", "GPU Memory Junction")))
                            if v is not None), True))
    if d.get("capteurs"):
        t = [f"{lib} {v:.0f} °C" for lib, v in (("VRM", _cap(d, "Temperature", "VRM MOS")),
                                               ("chipset", _cap(d, "Temperature", "PCH")),
                                               ("boîtier", _cap(d, "Temperature", "System"))) if v is not None]
        ram_t = [f"{c['v']:.0f}" for c in d["capteurs"]
                 if c.get("t") == "Temperature" and str(c.get("n", "")).startswith("DIMM") and _num(c.get("v")) is not None]
        v = [f"{lib} {x:.0f} tr/min" for lib, x in (("Pompe", _cap(d, "Fan", "Pump Fan")),
                                                     ("ventilo CPU", _cap(d, "Fan", "CPU Fan"))) if x is not None]
        f.append(("Carte mère & refroidissement", "\n".join(x for x in (
            " · ".join(t), f"RAM {' / '.join(ram_t)} °C" if ram_t else "", " · ".join(v)) if x) or "—", True))
    dl = []
    for k in d.get("disques") or []:
        sante = "✅" if k.get("sante") == "Healthy" else f"⚠️ {_s(k.get('sante'), 15)}"
        dl.append(f"{sante} {_s(k.get('nom'), 24)} {fmt.humanize_bytes(k.get('o'))} · "
                  f"{k.get('temp', '?')} °C · usure {k.get('usure', '?')} % · fw {_s(k.get('firmware'), 10)}")
    for v in d.get("volumes") or []:
        if v.get("o"):
            dl.append(f"{_s(v.get('lettre'), 2)}: {_s(v.get('nom'), 20)} — {fmt.humanize_bytes(v.get('libre_o'))} libres "
                      f"sur {fmt.humanize_bytes(v.get('o'))} {fmt.pct_bar(100 * (v['o'] - (v.get('libre_o') or 0)) / v['o'], 8)}")
    f.append(("Stockage", "\n".join(dl) or "—", False))
    m = d.get("maj")
    if m:
        w, lg = m.get("windows") or [], m.get("logiciels") or []
        txt = f"Windows Update : **{len(w)}** en attente" + (" · 🔁 redémarrage requis" if m.get("redemarrage") else "")
        txt += f"\nLogiciels (winget) : **{len(lg)}**" + (f" — {_s(', '.join(map(str, lg)), 300)}" if lg else "")
        if m.get("ts"):
            txt += f"\n_vérifié <t:{int(m['ts'])}:R>_"
        f.append(("Mises à jour", txt, False))
    return f


def champs_reseau(d, port_c):
    f = []
    r = d.get("reseau") or {}
    if r:
        f.append(("Carte du PC", f"{_s(r.get('carte'))}\nLien **{_s(r.get('vitesse'), 12)}** · PCIe {_s(r.get('pcie_vitesse'), 10)} "
                  f"**x{r.get('pcie_lignes', '?')}**\nPilote {_s(r.get('pilote'), 15)}\n"
                  f"IP `{_s(r.get('ip'), 15)}` · MAC `{_s(r.get('mac'), 17)}`", True))
        f.append(("Trafic depuis le démarrage", f"⬇️ {fmt.humanize_bytes(r.get('rx_o'))} · ⬆️ {fmt.humanize_bytes(r.get('tx_o'))}\n"
                  f"Erreurs réception {r.get('rx_err', '?')} · rejets {r.get('rx_rejet', '?')} · "
                  f"erreurs émission {r.get('tx_err', '?')}", True))
    pl = []
    for h, p in (d.get("ping") or {}).items():
        nom = "Passerelle" if h.startswith("10.") else "Internet"
        pl.append(f"{nom} `{_s(h, 15)}` : moy {p.get('moy', '—')} ms · max {p.get('max', '—')} ms · perdus {p.get('perdus', '?')}/5")
    if pl:
        f.append(("Latence (5 pings depuis le PC)", "\n".join(pl), False))
    if port_c:
        lien = "🟢 lien" if port_c.get("lien") else "⚫ pas de lien"
        f.append(("Port C du R820 (`enp68s0f2`)", f"{lien} · {_s(port_c.get('vitesse'), 12)}\n"
                  f"Paquets perdus en réception : {port_c.get('rx_discards', '?')} · "
                  f"pauses reçues du PC : {port_c.get('rx_pause_frames', '?')} (cumul depuis le démarrage du R820)", False))
    return f


def build(res, quoi, now=None, stale=None, nom=TITRE):
    """Embed #materiel (quoi="materiel") ou #reseau (quoi="reseau")."""
    now = now or int(time.time())
    titre, coul, desc = entete(res, now, stale, nom)
    d = res.get("dernier") or {}
    al = (alertes_materiel(d) if quoi == "materiel" else alertes_reseau(d)) if d else []
    if al and res.get("etat") == "allume":
        coul = fmt.YELLOW
    if al:
        desc += "\n" + "\n".join(f"⚠️ {a}" for a in al)
    emb = discord.Embed(title=titre, description=desc[:4000], color=coul)
    champs = champs_materiel(d) if quoi == "materiel" else champs_reseau(d, res.get("port_c") or {})
    for champ, val, inline in (champs if d or quoi == "reseau" else []):
        emb.add_field(name=champ, value=(val or "—")[:1024], inline=inline)
    emb.set_footer(text="Relevé toutes les 30 s (🔄 = tout de suite) via l'hyperviseur (clé SSH dédiée, lecture seule) · pc-status")
    return emb


# ============================================================ cog
class Pc(commands.Cog):
    """« 🖥️ PC de Nico » épinglé dans #materiel et #reseau."""
    titre = TITRE
    prefixe = "pc"          # custom_id des boutons et journal
    option = ""             # ajoutée à pc-status
    cle_msgs = "pc_msgs"    # bot.state : ids des messages épinglés
    wol_mac = WOL_MAC
    wol_message = ("⚡ Signal de réveil envoyé. Le PC répond en ~30 s ; appuie sur 🔄 ensuite "
                   "(ou attends le prochain relevé, 30 s).")

    def __init__(self, bot):
        self.bot = bot
        self._last = None
        self._last_ok = None
        self.last_error = None
        self._verrou = asyncio.Lock()  # boucle et bouton 🔄 ne publient jamais en même temps

    async def cog_load(self):
        if not self.bot.cfg.pc_enabled:
            log.warning("pc: PC_ENABLED=false, cog inactif")
            return
        self.views = {"materiel": PcView(self), "reseau": PcView(self, wake=False)}
        self.bot.add_view(self.views["materiel"])  # porte les deux custom_id : persistance après redémarrage
        self.poll.change_interval(seconds=self.bot.cfg.pc_poll_seconds)
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    async def _collect(self, maj=False):
        """maj=True (bouton 🔄) : le PC refait aussi la recherche des mises à jour (~30 s de plus)."""
        cmd = self.bot.cfg.pc_status_cmd + self.option + (" --maj" if maj else "")
        try:
            raw = await run_readonly(self.bot.cfg, cmd, timeout=180 if maj else 100)
        except Exception as e:  # noqa: BLE001 — hyperviseur injoignable ≠ PC éteint
            self.last_error = f"SSH hyperviseur : {e}"
            log.warning("%s: lecture impossible: %s", self.prefixe, e)
            return None
        res = parse(raw)
        if res is None:
            self.last_error = "sortie de pc-status vide ou illisible"
            log.warning("%s: %s", self.prefixe, self.last_error)
            return None
        self.last_error = None
        return res

    def _salons(self):
        prov = getattr(self.bot.get_cog("Provision"), "prov", None) or self.bot.state.get("prov") or {}
        s = prov.get("super") or {}
        return {"materiel": s.get("materiel"), "reseau": s.get("reseau")}

    async def _publish(self, res, stale=None):
        msgs = dict(self.bot.state.get(self.cle_msgs) or {})
        for quoi, cid in self._salons().items():
            if not cid:
                continue
            ch = self.bot.get_channel(cid)
            if ch is None:
                try:
                    ch = await self.bot.fetch_channel(cid)
                except Exception as e:  # noqa: BLE001
                    log.warning("pc: salon #%s injoignable: %s", quoi, e)
                    continue
            view = getattr(self, "views", {}).get(quoi)
            _m, mid = await pin_edit(ch, build(res, quoi, stale=stale, nom=self.titre), message_id=msgs.get(str(cid)),
                                     view=view, label=f"#{quoi} ({self.prefixe})", log=log)
            if mid and msgs.get(str(cid)) != mid:
                msgs[str(cid)] = mid
                self.bot.state.set(self.cle_msgs, msgs)

    async def _tour(self, maj=False):
        res = await self._collect(maj)
        if res is None:
            if self._last is not None:
                await self._publish(self._last, stale=(int(time.time() - self._last_ok), self.last_error or "?"))
            return False
        prev = (self._last or {}).get("etat")
        if prev and prev != res["etat"]:
            log.info("%s: %s -> %s", self.prefixe, prev, res["etat"])
        await self._publish(res)
        self._last, self._last_ok = res, time.time()
        return True

    async def refresh_now(self):
        async with self._verrou:
            return await self._tour(maj=True)

    @tasks.loop(seconds=30)
    async def poll(self):
        async with self._verrou:
            await self._tour()

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


class Pc2(Pc):
    """PC2 (PC-Nico, 10.3.10.11) : sa carte 10G X520 n'a pas de WoL, réveil par la Realtek 2.5G."""
    titre = "🖥️ PC2 de Nico"
    prefixe = "pc2"
    option = " --pc2"
    cle_msgs = "pc2_msgs"
    wol_mac = "d8:bb:c1:03:36:c9"
    wol_message = ("⚡ Signal de réveil envoyé à PC2. Il ne peut l'entendre que si la prise réseau **2.5G** de sa "
                   "carte mère est câblée au SODOLA (réveil pas encore testé). Appuie sur 🔄 dans 1 min.")


async def setup(bot):
    await bot.add_cog(Pc(bot))
    await bot.add_cog(Pc2(bot))
