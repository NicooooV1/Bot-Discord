"""dhcp_inconnus — signale dans le salon URGENT tout appareil hors liste blanche MAC (Nico 19/12/2026).

Filtrage MAC du routeur CT140 (niveaux 1+2) : dnsmasq ignore toute demande DHCP d'une MAC absente
de /etc/routeur/macs-ok (hors invités Proxmox bc:24:11) et nft bloque son trafic routé. Nico : « au
cas où j'oublie à un moment cette règle de sécurité » → chaque refus est relayé ici, avec la commande
pour autoriser l'appareil.

CE QUE FAIT CE COG
  - toutes les 60 s, lit le journal dnsmasq de CT140 via l'hyperviseur (lecture seule, `run_readonly`) ;
  - garde les lignes « DHCPxxx(ethNN) <mac> ignored » ; une alerte par MAC toutes les 6 h au plus
    (un appareil refusé réessaie toutes les quelques secondes).
CE QU'IL NE FAIT PAS
  - il n'autorise rien : l'ajout reste une décision humaine (`mac-autoriser` sur CT140) ;
  - un appareil en IP FIXE ne fait pas de DHCP : il est bloqué par nft mais pas signalé ici.
"""
import logging
import re
import time

import discord
from discord.ext import commands, tasks

from ..core.nodeshell import run_readonly

log = logging.getLogger("discord-bot.dhcp_inconnus")

LIGNE = re.compile(r"^(\d+(?:\.\d+)?) .*DHCP[A-Z]+\((eth\d+)\) ((?:[0-9a-f]{2}:){5}[0-9a-f]{2}) ignored\s*$")
VLAN = {"eth10": "VLAN 10 · gestion", "eth20": "VLAN 20 · services", "eth30": "VLAN 30 · bench",
        "eth40": "VLAN 40 · VPS", "eth50": "VLAN 50 · externe"}
RAPPEL_S = 6 * 3600
OUBLI_S = 7 * 86400


# ============================================================ fonctions pures (testées)
def parse(raw):
    """Sortie journalctl -o short-unix -> [(ts, iface, mac)] des demandes ignorées."""
    out = []
    for l in (raw or "").splitlines():
        m = LIGNE.match(l.strip())
        if m:
            out.append((float(m.group(1)), m.group(2), m.group(3)))
    return out


def a_signaler(evts, vus, now):
    """Une alerte par MAC au plus toutes les RAPPEL_S. Renvoie (alertes, vus mis à jour)."""
    vus = {m: t for m, t in vus.items() if now - t < OUBLI_S}
    alertes = []
    for ts, iface, mac in evts:
        if ts - vus.get(mac, 0) >= RAPPEL_S:
            vus[mac] = ts
            alertes.append((ts, iface, mac))
    return alertes, vus


def embed(ts, iface, mac):
    e = discord.Embed(title="🚨 Appareil inconnu sur le réseau", colour=discord.Colour.red(),
                      description="Une adresse MAC hors liste blanche a demandé une adresse IP. "
                                  "CT140 a **refusé le DHCP** et **bloque son trafic**.")
    e.add_field(name="MAC", value=f"`{mac}`")
    e.add_field(name="Réseau", value=VLAN.get(iface, iface))
    e.add_field(name="Heure", value=f"<t:{int(ts)}:f>")
    e.add_field(name="C'est à toi ? Pour l'autoriser (sans coupure), sur l'hyperviseur :",
                value=f'`pct exec 140 -- /usr/local/sbin/mac-autoriser {mac} "nom de l\'appareil"`', inline=False)
    e.set_footer(text="Filtrage MAC CT140 · règle du 19/12/2026 · une alerte par appareil toutes les 6 h")
    return e


# ============================================================ cog
class DhcpInconnus(commands.Cog):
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
            log.warning("dhcp_inconnus: salon urgent %s injoignable: %s", cid, e)
            return None

    @tasks.loop(seconds=60)
    async def poll(self):
        st = dict(self.bot.state.get("dhcp_inconnus") or {})
        now = time.time()
        depuis = float(st.get("depuis") or now - 600)
        cmd = (f"pct exec 140 -- journalctl -u dnsmasq --since @{int(depuis)} -o short-unix "
               f"--no-pager --grep ' ignored$'")
        try:
            raw = await run_readonly(self.bot.cfg, cmd, timeout=30)
        except Exception as e:  # noqa: BLE001 — SSH KO ≠ réseau attaqué : on réessaie
            log.warning("dhcp_inconnus: lecture impossible: %s", e)
            return
        evts = [e for e in parse(raw) if e[0] > depuis]
        alertes, vus = a_signaler(evts, st.get("vus") or {}, now)
        if alertes:
            ch = await self._urgent()
            if ch is None:
                return  # pas de salon : on ne consomme rien, on réessaie
            for a in alertes:
                await ch.send(embed=embed(*a), allowed_mentions=discord.AllowedMentions.none())
        st["depuis"] = max([depuis] + [e[0] for e in evts])
        st["vus"] = vus
        self.bot.state.set("dhcp_inconnus", st)

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(DhcpInconnus(bot))
