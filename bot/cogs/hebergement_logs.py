"""Journal de l'hébergeur nicov1 dans #hebergement-logs — catégorie 🔒 Lock, propriétaire uniquement
(demande Nico 2026-12-07 : « avoir les logs sur le grafana, influxDB et bot discord » pour les redirections
<sous-domaine>.nicov1.fr vers les VPS clients).

Sources (Loki, lecture seule) :
  • {host="reverseproxy", unit="redir-sync.service"} : ajouts / retraits / refus de redirections et
    « boutique injoignable » (script /usr/local/sbin/redir-sync.py de CT116) -> TOUT est publié ;
  • {job="caddy"} | json | redirection="vps" : requêtes servies par ces redirections (champ posé par
    `log_append redirection vps` dans les blocs générés) -> réponses ≥ 500 publiées une par une
    (plafond par cycle), et un bilan horaire du trafic par site. Les 4xx (robots qui cherchent /.env, wp-login…)
    ne sont que comptées dans le bilan (Nico 26/12).
Erreurs des VPS clients (07/12, demande Nico « ses erreurs doivent être enregistrées sur Discord ») : chaque
VPS (VMID 4000-4999, pool vps) écrit toutes les 10 min ses NOUVELLES erreurs système dans
/var/log/nicov1-erreurs.log (timer nicov1-erreurs posé par le vendor-data cloud-init) ; le bot lit CE fichier
via l'agent QEMU (droit VM.GuestAgent.FileRead seul) et publie les relevés non vides, une fois par `run=`.
Le site en panne (sonde Telegraf -> Influx -> alerte Grafana « Service public down ») part déjà dans #alertes
par grafana_alerts : ce cog n'alerte pas.
Mêmes garde-fous que dolibarr_logs : curseurs persistés, avancés seulement après envoi réussi, premier
démarrage calé sur le présent, texte de journal neutralisé (backticks, mentions, longueur).
"""
import asyncio
import json
import logging
import time
from collections import Counter

import discord
from discord.ext import commands, tasks

from .dolibarr_logs import _safe, chunk

log = logging.getLogger("discord-bot.hebergementlogs")

Q_SYNC = '{job="systemd-journal", host="reverseproxy", unit="redir-sync.service"}'
Q_HTTP = '{job="caddy"} | json | redirection="vps"'
FETCH_LIMIT = 1000
MAX_ERRORS_PER_CYCLE = 20
DIGEST_EVERY = 3600
VPS_RANGE = range(4000, 5000)
VPS_FILE = "/var/log/nicov1-erreurs.log"
VPS_MAX_LINES = 25
LEVEL_ICON = {"err": "🔴", "crit": "🔴", "warning": "🟠"}


def render_sync(level, line):
    return f"{LEVEL_ICON.get(level, '🌐')} redirections · {_safe(line)}"


def parse_http(line):
    """Ligne JSON Caddy -> (host, status, méthode, uri, ip client) ; None si illisible."""
    try:
        d = json.loads(line)
        r = d.get("request", {})
        return r.get("host", "?"), int(d.get("status", 0)), r.get("method", "?"), r.get("uri", "?"), \
            r.get("client_ip") or r.get("remote_ip", "?")
    except (ValueError, TypeError, AttributeError):
        return None


def render_http(h):
    host, status, method, uri, ip = h
    return f"🔴 `{_safe(host, 60)}` {status} {_safe(method, 8)} {_safe(uri, 160)} · {_safe(ip, 45)}"


def digest(counts):
    """{host: Counter({'2xx': n, ...})} -> texte du bilan horaire, ou None si aucun trafic."""
    if not counts:
        return None
    lines = ["📊 Trafic de la dernière heure (redirections VPS) :"]
    for host in sorted(counts):
        c = counts[host]
        detail = ", ".join(f"{k} ×{c[k]}" for k in sorted(c))
        lines.append(f"• `{_safe(host, 60)}` : {sum(c.values())} requêtes ({detail})")
    return "\n".join(lines)


def parse_vps_report(text):
    """Contenu de nicov1-erreurs.log -> (run, [lignes]) ; (None, []) si en-tête absent/illisible."""
    lines = (text or "").splitlines()
    if not lines or not lines[0].startswith("run="):
        return None, []
    run = lines[0].split()[0][4:]
    return (run or None), [l for l in lines[1:] if l.strip()]


def render_vps(vmid, name, lines):
    head = f"🖥️ VPS {vmid} `{_safe(name or '?', 40)}` · {len(lines)} erreur(s) système"
    shown = [f"• {_safe(l, 220)}" for l in lines[:VPS_MAX_LINES]]
    if len(lines) > VPS_MAX_LINES:
        shown.append(f"⤷ +{len(lines) - VPS_MAX_LINES} autres (journalctl -p err dans le VPS)")
    return "\n".join([head] + shown)


class HebergementLogs(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.channel_id = (bot.state.get("prov", {}) or {}).get("hebergement_logs")
        self._cur = {"sync": bot.state.get("hebergement_cursor_sync"), "http": bot.state.get("hebergement_cursor_http")}
        self._counts = {}
        self._digest_at = time.time() + DIGEST_EVERY

    async def cog_load(self):
        if self.bot.loki.enabled:
            self.poll.start()
        self.poll_vps.start()

    async def cog_unload(self):
        self.poll.cancel()
        self.poll_vps.cancel()

    async def _fetch(self, key, logql):
        """Lignes depuis le curseur `key` ; [] au premier démarrage (curseur posé au présent), None si Loki KO."""
        if self._cur[key] is None:
            self._cur[key] = int(time.time() * 1e9)
            self.bot.state.set(f"hebergement_cursor_{key}", self._cur[key])
            return []
        return await self.bot.loki.query_since(logql, self._cur[key] + 1, limit=FETCH_LIMIT)

    def _advance(self, key, rows):
        if rows:
            self._cur[key] = int(rows[-1][0] * 1e9)
            self.bot.state.set(f"hebergement_cursor_{key}", self._cur[key])

    @tasks.loop(seconds=30)
    async def poll(self):
        ch = self.bot.get_channel(self.channel_id) if self.channel_id else None
        if ch is None:
            return  # pas encore provisionné : curseurs figés, rien de perdu
        sync = await self._fetch("sync", Q_SYNC)
        http = await self._fetch("http", Q_HTTP)
        blocks = [render_sync(lab.get("level", "info"), line) for _, lab, line in (sync or [])]
        errors = []
        for _, _, line in http or []:
            h = parse_http(line)
            if h is None:
                continue
            self._counts.setdefault(h[0], Counter())[f"{h[1] // 100}xx"] += 1
            if h[1] >= 500:
                errors.append(h)
        blocks += [render_http(h) for h in errors[:MAX_ERRORS_PER_CYCLE]]
        if len(errors) > MAX_ERRORS_PER_CYCLE:
            blocks.append(f"⤷ +{len(errors) - MAX_ERRORS_PER_CYCLE} autres réponses ≥ 500 ce cycle (détail dans Grafana/Loki)")
        if time.time() >= self._digest_at:
            d = digest(self._counts)
            if d:
                blocks.append(d)
            self._counts, self._digest_at = {}, time.time() + DIGEST_EVERY
        try:
            for msg in chunk(blocks):
                await ch.send(msg[:2000], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("hebergement_logs: envoi échoué — rejoué au cycle suivant", exc_info=True)
            return
        self._advance("sync", sync)
        self._advance("http", http)

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=120)
    async def poll_vps(self):
        ch = self.bot.get_channel(self.channel_id) if self.channel_id else None
        if ch is None:
            return
        try:
            vms = await asyncio.to_thread(self.bot.pve.resources)
        except Exception:
            log.warning("hebergement_logs: liste des VPS illisible", exc_info=True)
            return
        seen = dict(self.bot.state.get("hebergement_vps_runs") or {})
        for r in vms:
            vmid = r.get("vmid")
            if r.get("type") != "qemu" or r.get("status") != "running" or vmid not in VPS_RANGE:
                continue
            try:
                text = await asyncio.to_thread(self.bot.pve.agent_file_read, vmid, VPS_FILE)
            except Exception:
                continue  # agent pas prêt, fichier absent (VPS d'avant le 07/12), RHEL qui bloque guest-file-*
            run, lines = parse_vps_report(text)
            if run is None or seen.get(str(vmid)) == run:
                continue
            if lines:
                try:
                    for msg in chunk([render_vps(vmid, r.get("name"), lines)]):
                        await ch.send(msg[:2000], allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    log.warning("hebergement_logs: envoi VPS %s échoué — rejoué", vmid, exc_info=True)
                    continue
            seen[str(vmid)] = run
            self.bot.state.set("hebergement_vps_runs", seen)

    @poll_vps.before_loop
    async def _before_vps(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(HebergementLogs(bot))
