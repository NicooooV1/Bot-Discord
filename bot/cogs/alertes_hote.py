"""Relais des alertes de l'HÔTE vers #alertes — 2026-12-16.

POURQUOI : les scripts de l'hyperviseur (sel-hw-alert, sauvegarde-config-hote,
test-restauration, verif-post-maj, sauvegarde-1fichier) postaient sur un webhook Discord
qui a été supprimé (règle Nico : pas de webhook, les alertes passent par le bot) — leurs
alertes partaient dans le vide, sans erreur visible.

COMMENT : chaque script dépose son message (format webhook Discord : content / username /
embeds) avec `/usr/local/bin/alerte-bot` dans /var/spool/bot-alertes. Ce cog relève la
boîte toutes les 60 s par le SSH lecture seule de la supervision (`run_readonly`, même clé
que vpn) avec `alerte-bot --depuis <dernier id>` et poste chaque message dans #alertes. Le
curseur (dernier id posté) est en state : rien n'est supprimé côté hôte, le ménage est
fait par systemd-tmpfiles (30 j). Un envoi Discord raté = on s'arrête, on reprend au
prochain passage (jamais de perte, au pire un doublon).
"""
import json
import logging
import shlex

import discord
from discord.ext import commands, tasks

from bot.core.nodeshell import run_readonly

log = logging.getLogger("discord-bot.alertes_hote")

CMD = "/usr/local/bin/alerte-bot --depuis "
STATE_KEY = "alertes_hote_curseur"


def parse(raw):
    """Sortie de `alerte-bot --depuis` → [(id, payload dict)], lignes illisibles ignorées."""
    out = []
    for line in (raw or "").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("payload"), dict):
            out.append((d["id"], d["payload"]))
    return sorted(out, key=lambda x: x[0])


def to_message(payload):
    """Payload webhook → (content, [Embed]). L'expéditeur (username) est gardé en tête."""
    who = str(payload.get("username") or "Hôte R820")[:80]
    embeds = []
    for e in (payload.get("embeds") or [])[:10]:
        if not isinstance(e, dict):
            continue
        try:
            emb = discord.Embed.from_dict(e)
        except Exception:  # noqa: BLE001 — embed malformé : on garde au moins le texte
            emb = discord.Embed(description=str(e.get("description", ""))[:4000])
        if emb.description and len(emb.description) > 4000:
            emb.description = emb.description[:3990] + "…"
        if not emb.author.name:
            emb.set_author(name=who)
        embeds.append(emb)
    content = str(payload.get("content") or "")
    if content:
        content = f"**{who}** — {content}"[:2000]
    if not content and not embeds:
        content = f"**{who}** — (message vide)"
    return content or None, embeds


class AlertesHote(commands.Cog):
    """Boîte aux lettres hôte → #alertes (remplace les webhooks Discord des scripts)."""

    def __init__(self, bot):
        self.bot = bot
        self.last_error = None

    async def cog_load(self):
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    async def _channel(self):
        cid = self.bot.cfg.alert_channel_id
        if not cid:
            return None
        return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)

    @tasks.loop(seconds=60)
    async def poll(self):
        cfg = self.bot.cfg
        cur = self.bot.state.get(STATE_KEY, "") or ""
        try:
            raw = await run_readonly(cfg, CMD + shlex.quote(cur), timeout=30)
        except Exception as e:  # noqa: BLE001 — SSH KO : on réessaiera, rien n'est perdu côté hôte
            if self.last_error is None:
                log.warning("alertes_hote: relève impossible: %s", e)
            self.last_error = str(e)
            return
        self.last_error = None
        items = parse(raw)
        if not items:
            return
        try:
            ch = await self._channel()
        except Exception as e:  # noqa: BLE001
            log.warning("alertes_hote: #alertes injoignable: %s", e)
            return
        if ch is None:
            log.warning("alertes_hote: ALERT_CHANNEL_ID non défini, %d alerte(s) en attente", len(items))
            return
        for aid, payload in items:
            content, embeds = to_message(payload)
            try:
                await ch.send(content=content, embeds=embeds,
                              allowed_mentions=discord.AllowedMentions.none())
            except Exception as e:  # noqa: BLE001 — on reprendra à cet id au prochain passage
                log.warning("alertes_hote: envoi de %s raté: %s", aid, e)
                return
            self.bot.state.set(STATE_KEY, aid)

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(AlertesHote(bot))
