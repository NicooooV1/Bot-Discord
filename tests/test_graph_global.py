"""Graphes globaux de /graph : étiquettes, séries écartées, transformations."""
import asyncio
import types
import unittest

from bot.cogs import graphs


class FakeInflux:
    def __init__(self, data):
        self.data, self.calls = data, []

    async def field_series(self, measurement, field, rng, key, where, rate):
        self.calls.append((measurement, field, where, rate))
        return self.data.get((measurement, field), {})


def run(m, data):
    bot = types.SimpleNamespace(cfg=types.SimpleNamespace(pve_node="pve"),
                                influx=FakeInflux(data))
    return asyncio.run(graphs.global_series(bot, m, "24h")), bot.influx.calls


class GlobalSeries(unittest.TestCase):
    def test_temperatures_labels_and_dropped_ipmi_cpu(self):
        out, _ = run("temp", {
            ("node_hwmon_temp_celsius", "gauge"): {"platform_coretemp_0": ([1], [40.0])},
            ("node_ipmi_temperature_celsius", "gauge"): {
                "Inlet Temp": ([1], [19.0]), "Temp": ([1], [49.0])},
        })
        self.assertEqual(set(out), {"CPU1", "Air entrant"})   # « Temp » IPMI écartée

    def test_transform_keeps_holes(self):
        out, calls = run("equip", {("synology", "cpu_idle_pct"): {"cpu_idle_pct": ([1, 2], [25.0, None])}})
        self.assertEqual(out["NAS"][1], [75.0, None])

    def test_counter_rate_and_node_filter(self):
        out, calls = run("wan", {("net", "bytes_sent"): {"bytes_sent": ([1], [1e6])}})
        self.assertEqual(out["Descendant"][1], [8.0])          # 1 Mo/s = 8 Mb/s
        self.assertTrue(all(rate for *_x, rate in calls))
        _, calls = run("load", {})
        self.assertTrue(all('r.host=="pve"' in where for _m, _f, where, _r in calls))

    def test_choices_fit_discord(self):
        self.assertLessEqual(len(graphs.METRICS + graphs.GLOBAL_CHOICES), 25)


if __name__ == "__main__":
    unittest.main()
