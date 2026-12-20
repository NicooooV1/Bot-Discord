"""Switch SODOLA SL902 (10.3.10.253) — lecture de son interface web, LECTURE SEULE (Nico 19/12/2026).

Le switch n'a pas de SNMP : on lit `info.cgi` (uptime, état/vitesse des ports) et
`port.cgi?page=stats` (octets par port). Lu par `/usr/local/sbin/sodola-status` SUR L'HYPERVISEUR
(identifiants dans /root/.sodola_pw de l'hôte, jamais dans le bot). Les compteurs sont écrits « haut-bas » (2 mots de 32 bits).
`None` = lecture impossible, jamais « switch vide ».
"""
import re

PORTS = {1: "eno1 LAN", 2: "eno2 invité", 3: "invité", 4: "invité", 5: "NAS", 6: "PC (WoL)", 7: "invité", 8: "iDRAC", 9: "SFP+"}  # 3/4 en VLAN50 depuis le 20/12

_LIGNE_STATS = re.compile(
    r"<td>Port (\d+)</td>\s*<td>(\w+)</td>\s*<td>Link (Up|Down)</td>\s*"
    r"<td[^>]*>(\d+)-(\d+)</td>\s*<td[^>]*>(\d+)-(\d+)</td>\s*<td[^>]*>(\d+)-(\d+)</td>\s*<td[^>]*>(\d+)-(\d+)</td>")
_LIGNE_INFO = re.compile(r"<td>Port (\d+)</td>\s*<td>Link (Up|Down)</td>\s*<td>[^<]*</td>\s*<td>([^<]*)</td>")
_UPTIME = re.compile(r"(\d+)Day(\d+)Hour(\d+)Minute(\d+)Second")


def _u64(hi, lo):
    return int(hi) * 4294967296 + int(lo)


def parse(info_html, stats_html):
    """HTML des deux pages -> {"uptime": s|None, "ports": [{port, nom, up, vitesse, tx, rx}]} ou None."""
    lignes = _LIGNE_STATS.findall(stats_html or "")
    if not lignes:
        return None
    vit = {int(p): v.strip() for p, _, v in _LIGNE_INFO.findall(info_html or "")}
    m = _UPTIME.search(info_html or "")
    up = None
    if m:
        d, h, mi, s = map(int, m.groups())
        up = ((d * 24 + h) * 60 + mi) * 60 + s
    ports = []
    for g in lignes:
        p = int(g[0])
        ports.append({"port": p, "nom": PORTS.get(p, f"port {p}"), "up": g[2] == "Up",
                      "vitesse": vit.get(p, ""), "tx": _u64(g[7], g[8]), "rx": _u64(g[9], g[10])})
    return {"uptime": up, "ports": ports}


SEP = "=====STATS====="


async def lire(cfg, timeout=20):
    """Relevé du switch via `sodola-status` sur l'hyperviseur (CT106 ne joint pas le switch,
    et les identifiants restent côté hôte), ou None (injoignable / page illisible)."""
    from .nodeshell import run_readonly
    try:
        raw = await run_readonly(cfg, cfg.sodola_status_cmd, timeout=timeout)
    except Exception:  # noqa: BLE001 — SSH KO = None, l'appelant l'affiche « muet »
        return None
    if SEP not in (raw or ""):
        return None
    info, stats = raw.split(SEP, 1)
    return parse(info, stats)
