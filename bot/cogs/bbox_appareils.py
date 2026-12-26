"""bbox_appareils — signale dans #wifi tout appareil NON AUTORISÉ sur le réseau de la Bbox (Nico 24/12/2026).

Le filtrage est fait par CT140 (table nft `maison_filtre`, liste /etc/routeur/maison-macs-ok) : un inconnu garde
le DHCP et le DNS, ce qui permet de l'identifier, mais n'a ni Internet ni accès au serveur.

CE QUE FAIT CE COG
  - toutes les 2 min, lance `bbox-status` SUR L'HYPERVISEUR (lecture seule) ;
  - une alerte par adresse MAC connectée et non autorisée, avec ce qu'est l'appareil (« quoi ») et la commande
    pour l'autoriser ; pas encore identifié : l'alerte est corrigée dès qu'il l'est, pendant 24 h.
  - bouton « Autoriser » sous l'alerte (rôle O de R820 + 2FA) : `maison-autoriser` sur CT140, effet immédiat ;
  - /maison pause et /maison reprise (rôle O de R820 + 2FA) : coupe / rétablit tout le Wi-Fi et la télé sauf les
    essentiels, via `maison-pause` SUR L'HYPERVISEUR, qui rétablit seul à l'heure de fin.
CE QU'IL NE FAIT PAS
  - il n'autorise jamais de lui-même ;
  - si la liste de CT140 est illisible (autorise = null), il n'alerte pas.
"""
import datetime as dt
import json
import logging
import re
import shlex
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..core.gates import GatedView
from ..core.nodeshell import run_readonly
from ..core.permissions import deny_2fa, log_refusal, session_2fa_ok, tier_of
from ..views.confirm import ConfirmView

log = logging.getLogger("discord-bot.bbox_appareils")
ATTENTE_S = 86400  # au-delà, on ne corrige plus l'alerte
PAUSE_MAX_J = 31
PAUSE_CMD = "/usr/local/sbin/maison-pause"
AUTORISER_CMD = "pct exec 140 -- /usr/local/sbin/maison-autoriser"
MAC_RE = re.compile(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b")


# ============================================================ fonctions pures (testées)
def parse(raw):
    """Sortie JSON de bbox-status -> liste d'appareils, ou None si illisible."""
    try:
        d = json.loads(raw or "")
    except ValueError:
        return None
    return d if isinstance(d, list) and all(isinstance(x, dict) and x.get("mac") for x in d) else None


def adresse_privee(mac):
    """Bit « administré localement » : adresse aléatoire d'un téléphone/PC récent, pas du fabricant."""
    try:
        return bool(int(mac.split(":")[0], 16) & 2)
    except (ValueError, IndexError):
        return False


def nouveaux(appareils, signales):
    """Appareils connectés, non autorisés, pas encore signalés (sans doublon)."""
    vus, out = set(signales), []
    for a in appareils:
        if a.get("actif") and a.get("autorise") is False and a["mac"] not in vus:
            vus.add(a["mac"])
            out.append(a)
    return out


def identifies(appareils, attente, now):
    """(appareils en attente désormais identifiés, attente restante). `attente` : mac -> {msg, t}."""
    faits = [a for a in appareils if a["mac"] in attente and a.get("quoi")]
    macs = {a["mac"] for a in faits}
    return faits, {m: v for m, v in attente.items() if m not in macs and now - v["t"] < ATTENTE_S}


def parse_fin(txt, now):
    """« 25/12 18h », « demain 18:00 », « 18h30 » -> datetime ; ValueError si illisible, passé ou trop loin."""
    m = re.fullmatch(r"(?:(demain)\s+|(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s+)?(?:à\s+)?(\d{1,2})\s*[h:]\s*(\d{2})?",
                     (txt or "").strip().lower())
    if not m:
        raise ValueError("date illisible")
    demain, j, mois, an, h, mn = m.groups()
    fin = now.replace(hour=int(h), minute=int(mn or 0), second=0, microsecond=0)
    if j:
        fin = fin.replace(year=int(an or now.year), month=int(mois), day=int(j))
        if not an and fin <= now:
            fin = fin.replace(year=now.year + 1)  # « 02/01 » tapé fin décembre
    elif demain or fin <= now:
        fin += dt.timedelta(days=1)
    if not now < fin <= now + dt.timedelta(days=PAUSE_MAX_J):
        raise ValueError(f"la fin doit être à venir, dans {PAUSE_MAX_J} jours au plus")
    return fin


def parse_pause(raw):
    """Dernière ligne de `maison-pause` -> dict {ok, fin, erreur}."""
    try:
        d = json.loads((raw or "").strip().splitlines()[-1])
        return {"ok": bool(d["ok"]), "fin": d["fin"], "erreur": d["erreur"]}
    except (ValueError, IndexError, KeyError, TypeError):
        return {"ok": False, "fin": "", "erreur": "réponse illisible de l'hyperviseur"}


def fin_fr(fin):
    """« 2026-12-25 18:00 » -> « 25/12 à 18:00 »."""
    return f"{fin[8:10]}/{fin[5:7]} à {fin[11:16]}"


def mac_du_message(message):
    """MAC de l'appareil visé par une alerte, lue dans le champ MAC de son embed."""
    for e in message.embeds:
        for f in e.fields:
            m = MAC_RE.search(f.value) if f.name == "MAC" else None
            if m:
                return m.group()
    return None


def embed_autorise(mac, nom):
    return discord.Embed(title=f"✅ Appareil autorisé : {nom}"[:256], colour=discord.Colour.green(),
                         description=f"`{mac}`").set_footer(text="Filtrage CT140")


def embed(a):
    quoi = a.get("quoi") or ""
    e = discord.Embed(title=f"🚫 Appareil bloqué : {quoi or 'pas encore identifié'}"[:256], colour=discord.Colour.orange(),
                      description="Il n'est pas dans la liste des appareils autorisés à la maison : "
                                  "pas d'Internet ni d'accès au serveur tant que tu ne l'autorises pas.")
    e.add_field(name="C'est quoi ?", inline=False,
                value=f"**{quoi}**" if quoi else "Pas encore identifié : ce message sera corrigé dès que l'appareil aura contacté un service reconnu.")
    e.add_field(name="Nom", value=a.get("nom") or "(sans nom)")
    e.add_field(name="Connexion", value=a.get("lien") or "?")
    e.add_field(name="IP", value=a.get("ip") or "?")
    mac = f"`{a['mac']}`" + ("\nadresse privée (aléatoire) : souvent un téléphone déjà connu" if adresse_privee(a["mac"]) else "")
    e.add_field(name="MAC", value=mac, inline=False)
    fab = " · ".join(x for x in (a.get("fab"), a.get("type")) if x)
    if fab:
        e.add_field(name="Fabricant / type (selon la box)", value=fab, inline=False)
    e.set_footer(text="Filtrage CT140 · relevé toutes les 2 min · une seule alerte par appareil")
    return e


# ============================================================ autorisation depuis l'alerte
# discord.py 2.7 : Modal n'est plus une View -> pas de GatedView ; porte reposée dans on_submit
class NomModal(discord.ui.Modal, title="Autoriser cet appareil"):
    gate = None
    gate_reason = "porte (rôle O de R820 + session 2FA) reposée dans on_submit"

    nom = discord.ui.TextInput(label="Nom de l'appareil", placeholder="ex : iPhone de Paul", max_length=60)

    def __init__(self, cog, mac, message):
        super().__init__(timeout=300)
        self.cog, self.mac, self.message = cog, mac, message

    async def on_submit(self, itx):
        if await acces_ok(itx):
            await itx.response.defer(ephemeral=True, thinking=True)
            await self.cog.autoriser(itx, self.mac, str(self.nom.value), self.message)


class AlerteView(GatedView):
    """Bouton persistant ; l'adresse visée vit dans l'embed de l'alerte."""
    gate = "owner"

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    async def interaction_check(self, itx) -> bool:
        return await acces_ok(itx)  # rôle O seul : la porte « owner » laisserait aussi passer M

    @discord.ui.button(label="Autoriser", emoji="✅", style=discord.ButtonStyle.success, custom_id="bbox:autoriser")
    async def ok(self, itx, _button):
        mac = mac_du_message(itx.message)
        if mac is None:
            await itx.response.send_message("❌ Adresse MAC introuvable dans cette alerte.", ephemeral=True)
            return
        await itx.response.send_modal(NomModal(self.cog, mac, itx.message))


async def acces_ok(itx):
    """Rôle O de R820 (ou propriétaire / ADMIN_IDS) + session 2FA ; répond elle-même en cas de refus."""
    cfg = itx.client.cfg
    if (cfg.guild_id and itx.guild_id != cfg.guild_id) or tier_of(cfg, itx, None) != "O":
        log_refusal(itx, "role", "réseau maison : rôle O R820 requis")
        await itx.response.send_message("🔒 Réservé au rôle **O** de R820.", ephemeral=True)
        return False
    if not session_2fa_ok(itx):
        await deny_2fa(itx)
        return False
    return True


# ============================================================ cog
class BboxAppareils(commands.Cog):
    maison = app_commands.Group(name="maison", description="Réseau de la maison : couper ou rétablir le Wi-Fi et la télé.")

    def __init__(self, bot):
        self.bot = bot
        self.view = AlerteView(self)

    async def cog_load(self):
        self.bot.add_view(self.view)  # bouton persistant après redémarrage
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    async def _pause(self, args, timeout=150):
        try:
            return parse_pause(await run_readonly(self.bot.cfg, f"{PAUSE_CMD} {args}", timeout=timeout))
        except Exception as e:  # noqa: BLE001 — SSH KO ou trop long : résultat inconnu, on le dit
            return {"ok": False, "fin": "", "erreur": f"hyperviseur : {e or type(e).__name__}"}

    async def autoriser(self, itx, mac, nom, message):
        nom = " ".join(nom.replace("`", "'").split())
        try:
            raw = await run_readonly(self.bot.cfg, f"{AUTORISER_CMD} {mac} {shlex.quote(nom)} 2>&1", timeout=40)
        except Exception as e:  # noqa: BLE001
            raw = f"hyperviseur : {e or type(e).__name__}"
        ok = f"{mac} autorisée" in raw or f"{mac} déjà autorisée" in raw
        self.bot.audit.record(user=f"{itx.user}({itx.user.id})", action="maison-autoriser", target=f"{mac} {nom}",
                              result="ok" if ok else f"échec {raw.strip()[-200:]}")
        if not ok:
            await itx.followup.send(f"❌ Pas autorisé : `{raw.strip()[-300:] or 'aucune réponse'}`", ephemeral=True)
            return
        try:
            await message.edit(embed=embed_autorise(mac, nom), view=None)
        except discord.HTTPException as e:
            log.warning("bbox_appareils: alerte non mise à jour après autorisation: %s", e)
        fin = (await self._pause("etat"))["fin"]
        await itx.followup.send(f"✅ **{nom}** est autorisé." + (
            f" La coupure est en cours : il aura Internet à sa fin, le {fin_fr(fin)}." if fin else " Il a Internet maintenant."),
            ephemeral=True)

    @maison.command(name="pause", description="Coupe le Wi-Fi et la télé, sauf clims, radiateurs, caméras et alarme.")
    @app_commands.describe(fin="Quand rétablir : 18h, demain 18h, 25/12 18:00")
    async def pause(self, itx: discord.Interaction, fin: str):
        if not await acces_ok(itx):
            return
        try:
            quand = parse_fin(fin, dt.datetime.now())
        except ValueError as e:
            await itx.response.send_message(f"❌ {e}. Exemples : `18h`, `demain 18h`, `25/12 18:00`.", ephemeral=True)
            return
        cible = quand.strftime("%Y-%m-%d %H:%M")
        cv = ConfirmView(itx.user.id)
        await itx.response.send_message(
            f"⏸️ Couper le Wi-Fi et la télé de la maison jusqu'au **{fin_fr(cible)}** ? Restent connectés : clims, "
            "radiateurs, caméras, alarme. Tes propres appareils en Wi-Fi sont coupés aussi. "
            "Si une coupure est déjà en cours, sa fin est remplacée.", view=cv, ephemeral=True)
        await self._confirmer(itx, cv, f"on {shlex.quote(cible)}", "maison-pause", f"⏸️ Coupure active jusqu'au **{fin_fr(cible)}**.")

    @maison.command(name="reprise", description="Lève la coupure tout de suite (les appareils inconnus restent bloqués).")
    async def reprise(self, itx: discord.Interaction):
        if not await acces_ok(itx):
            return
        cv = ConfirmView(itx.user.id)
        await itx.response.send_message("▶️ Rétablir le Wi-Fi et la télé maintenant ? Les appareils non autorisés "
                                        "restent bloqués.", view=cv, ephemeral=True)
        await self._confirmer(itx, cv, "off", "maison-reprise", "▶️ Coupure levée.")

    async def _confirmer(self, itx, cv, args, action, succes):
        cv.message = await itx.original_response()
        await cv.wait()
        if not cv.value:
            await itx.followup.send("Annulé.", ephemeral=True)
            return
        r = await self._pause(args)
        self.bot.audit.record(user=f"{itx.user}({itx.user.id})", action=action, target=args,
                              result="ok" if r["ok"] else f"échec {r['erreur']}")
        await itx.followup.send(succes if r["ok"] else f"⚠️ Problème : {r['erreur']}."[:1900], ephemeral=True)

    async def _salon(self):
        prov = self.bot.state.get("prov") or {}
        cid = (prov.get("super") or {}).get("wifi") or getattr(self.bot.cfg, "alert_channel_id", 0)
        if not cid:
            return None
        try:
            return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
        except Exception as e:  # noqa: BLE001
            log.warning("bbox_appareils: salon %s injoignable: %s", cid, e)
            return None

    async def _corriger(self, a, msg_id):
        ch = await self._salon()
        try:
            if a.get("autorise"):  # autorisé entre-temps
                await ch.get_partial_message(msg_id).edit(embed=embed_autorise(a["mac"], a["quoi"]), view=None)
            else:
                await ch.get_partial_message(msg_id).edit(embed=embed(a), view=self.view)
        except (AttributeError, discord.HTTPException) as e:  # salon injoignable ou alerte supprimée
            log.warning("bbox_appareils: alerte %s non corrigée: %s", msg_id, e)

    @tasks.loop(seconds=120)
    async def poll(self):
        try:
            raw = await run_readonly(self.bot.cfg, self.bot.cfg.bbox_status_cmd, timeout=40)
        except Exception as e:  # noqa: BLE001 — SSH KO ≠ réseau attaqué : on réessaie
            log.warning("bbox_appareils: lecture impossible: %s", e)
            return
        app = parse(raw)
        if app is None:
            log.warning("bbox_appareils: sortie bbox-status illisible")
            return
        st = dict(self.bot.state.get("bbox_appareils") or {})
        signales = list(st.get("signales") or [])
        neufs = nouveaux(app, signales)
        faits, attente = identifies(app, st.get("attente") or {}, time.time())
        for a in faits:
            await self._corriger(a, st["attente"][a["mac"]]["msg"])
        if neufs:
            ch = await self._salon()
            if ch is None:
                return  # pas de salon : on ne mémorise rien, on réessaie
            for a in neufs:
                m = await ch.send(embed=embed(a), view=self.view, allowed_mentions=discord.AllowedMentions.none())
                if not a.get("quoi"):
                    attente[a["mac"]] = {"msg": m.id, "t": time.time()}
        st["signales"] = signales + [a["mac"] for a in neufs]
        st["attente"] = attente
        self.bot.state.set("bbox_appareils", {k: st[k] for k in ("signales", "attente")})

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(BboxAppareils(bot))
