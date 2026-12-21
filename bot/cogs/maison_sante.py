"""maison_sante — santé du réseau MAISON (box 192.168.1.x) dans le salon URGENT (Nico 20/12/2026).

Depuis le 19/12 (« niveau 3 »), tous les appareils de la maison passent par CT140 (DHCP, passerelle) et
par AdGuard (DNS, secours CT141). Ce cog prévient si l'un de ces maillons lâche, ou si la box perd les
réglages posés le 19/12 (remise à zéro, mise à jour du firmware).

CE QUE FAIT CE COG
  - toutes les 2 min, lance `maison-status` SUR L'HYPERVISEUR (lecture seule) ;
  - une vérification en échec 2 fois de suite (≈ 4 min) → UNE alerte ; retour à la normale → l'alerte est MODIFIÉE
    en « rétabli » (vert, heures de panne) au lieu d'un 2e message (Nico 21/12) ;
  - épingle une fois dans le salon urgent la procédure de secours (que faire si le serveur est éteint).
CE QU'IL NE FAIT PAS
  - il ne répare rien ;
  - il ne peut rien dire si le R820 entier est éteint (le bot tourne dessus) : c'est le rôle de la procédure épinglée.
"""
import json
import logging

import discord
from discord.ext import commands, tasks

from ..core.nodeshell import run_readonly

log = logging.getLogger("discord-bot.maison_sante")

SEUIL = 2  # échecs consécutifs avant alerte : un raté isolé (box lente, SSH) ne réveille personne

SECOURS = (
    "**Si la maison n'a plus Internet et que le serveur ne répond plus :**\n"
    "1. Sur un téléphone en 4G, ou en Wi-Fi sur la box : ouvrir `https://192.168.1.254` (mot de passe admin de la box).\n"
    "2. *Réseau → DHCP* : **activer** le DHCP de la box.\n"
    "3. *Wi-Fi* : désactiver puis réactiver le Wi-Fi (les appareils reprennent une adresse de la box et repartent directement sur Internet).\n"
    "4. Les radiateurs/clims mettent jusqu'à 5 min à revenir.\n\n"
    "**Serveur rallumé :** `/root/routeur-r820/maison-via-ct140/annuler.sh` n'est PAS nécessaire — "
    "couper de nouveau le DHCP de la box puis redémarrer son Wi-Fi suffit pour repasser par CT140.\n\n"
    "**Le bot prévient ici** si : CT140 s'arrête, Internet ne sort plus, le DHCP ou le DNS tombe, "
    "le secours DNS sert à la place de CT125, ou la box perd ses réglages (DHCP réactivé, IPv6 ouvert, WPS)."
)


# ============================================================ fonctions pures (testées)
def parse(raw):
    """Sortie JSON de maison-status -> liste de vérifications, ou None si illisible."""
    try:
        d = json.loads(raw or "")
    except ValueError:
        return None
    if not isinstance(d, list) or not all(isinstance(x, dict) and x.get("id") and isinstance(x.get("ok"), bool) for x in d):
        return None
    return d


def evaluer(checks, compteurs, alertes):
    """Met à jour les compteurs d'échecs ; renvoie (à_alerter, rétablis, compteurs, alertes).

    compteurs : {id: échecs consécutifs} ; alertes : ids déjà signalés (une seule alerte par panne)."""
    compteurs, alertes = dict(compteurs), set(alertes)
    a_alerter, retablis = [], []
    for c in checks:
        i = c["id"]
        if c["ok"]:
            compteurs.pop(i, None)
            if i in alertes:
                alertes.discard(i)
                retablis.append(c)
        else:
            compteurs[i] = compteurs.get(i, 0) + 1
            if compteurs[i] >= SEUIL and i not in alertes:
                alertes.add(i)
                a_alerter.append(c)
    return a_alerter, retablis, compteurs, sorted(alertes)


def embed_panne(c):
    e = discord.Embed(title=f"🔴 Maison : {c.get('titre') or c['id']}", colour=discord.Colour.red(),
                      description=c.get("detail") or "")
    if c["id"] in ("routeur", "internet", "dhcp", "dns"):
        e.add_field(name="Si ça dure", value="Procédure de secours épinglée dans ce salon (réactiver le DHCP de la box).", inline=False)
    e.set_footer(text="maison-status · relevé toutes les 2 min · alerte après 2 échecs de suite")
    return e


def embed_retabli(c, debut=None, fin=None):
    """debut/fin : datetimes de l'alerte et du retour (affichés à l'heure locale de chacun par Discord)."""
    d = c.get("detail") or ""
    if debut and fin:
        d = f"{d}\nEn panne de <t:{int(debut.timestamp())}:t> à <t:{int(fin.timestamp())}:t>".strip()
    return discord.Embed(title=f"✅ Maison : {c.get('titre') or c['id']} — rétabli",
                         colour=discord.Colour.green(), description=d)


# ============================================================ cog
class MaisonSante(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    async def _urgent(self):
        cid = getattr(self.bot.cfg, "urgent_channel_id", 0)
        if not cid:
            return None
        try:
            return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
        except Exception as e:  # noqa: BLE001
            log.warning("maison_sante: salon urgent %s injoignable: %s", cid, e)
            return None

    async def _epingler(self, ch, st):
        if st.get("procedure_epinglee"):
            return
        try:
            m = await ch.send(embed=discord.Embed(title="🆘 Maison sans Internet — procédure de secours",
                                                  colour=discord.Colour.dark_grey(), description=SECOURS))
            await m.pin()
            st["procedure_epinglee"] = m.id
        except Exception as e:  # noqa: BLE001 — sans droit d'épingler, on réessaie au prochain tour
            log.warning("maison_sante: épinglage impossible: %s", e)

    async def _retablir(self, ch, c, mid):
        """Corrige l'alerte d'origine en « rétabli » ; message introuvable (supprimé, alerte d'avant le 21/12) → nouveau message."""
        if mid:
            try:
                m = await ch.fetch_message(mid)
                await m.edit(embed=embed_retabli(c, m.created_at, discord.utils.utcnow()))
                return
            except Exception as e:  # noqa: BLE001
                log.info("maison_sante: alerte %s non modifiable (%s) : nouveau message", mid, e)
        await ch.send(embed=embed_retabli(c), allowed_mentions=discord.AllowedMentions.none())

    @tasks.loop(seconds=120)
    async def poll(self):
        try:
            raw = await run_readonly(self.bot.cfg, self.bot.cfg.maison_status_cmd, timeout=110)
        except Exception as e:  # noqa: BLE001 — SSH KO ≠ maison en panne
            log.warning("maison_sante: lecture impossible: %s", e)
            return
        checks = parse(raw)
        if checks is None:
            log.warning("maison_sante: sortie maison-status illisible")
            return
        st = dict(self.bot.state.get("maison_sante") or {})
        ch = await self._urgent()
        if ch is None:
            return
        await self._epingler(ch, st)
        a_alerter, retablis, st["compteurs"], st["alertes"] = evaluer(
            checks, st.get("compteurs") or {}, st.get("alertes") or [])
        msgs = dict(st.get("messages") or {})  # id de vérif -> id du message d'alerte, pour le corriger au retour
        for c in a_alerter:
            m = await ch.send(embed=embed_panne(c), allowed_mentions=discord.AllowedMentions.none())
            msgs[c["id"]] = m.id
        for c in retablis:
            await self._retablir(ch, c, msgs.pop(c["id"], None))
        st["messages"] = msgs
        self.bot.state.set("maison_sante", st)

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(MaisonSante(bot))
