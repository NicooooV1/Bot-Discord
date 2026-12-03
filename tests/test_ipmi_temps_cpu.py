"""ipmi_temps : la série IPMI « Temp » écrasée est remplacée par CPU1…n (coretemp)."""
import asyncio
import unittest

from bot.core.influx import Influx


class _Fake(Influx):
    def __init__(self, rows, cpus):
        self._rows, self._cpus = rows, cpus

    async def gauge_table(self, measurement, label_keys=()):
        return list(self._rows)

    async def cpu_package_temps(self):
        if isinstance(self._cpus, Exception):
            raise self._cpus
        return self._cpus


ROWS = [("Exhaust Temp", 34.0), ("Inlet Temp", 19.0), ("Temp", 46.0)]


class IpmiTempsTest(unittest.TestCase):
    def run_(self, cpus):
        return asyncio.run(_Fake(ROWS, cpus).ipmi_temps())

    def test_max_is_hottest_cpu(self):
        out = self.run_([(0, 43.0, 44.0), (1, 51.0, 50.0), (2, 57.0, 55.0), (3, 48.0, 47.0)])
        self.assertNotIn("Temp", dict(out))
        self.assertEqual(max(out, key=lambda x: x[1]), ("CPU3", 57.0))
        self.assertEqual(dict(out)["Inlet Temp"], 19.0)

    def test_fallback_without_coretemp(self):
        self.assertEqual(self.run_([]), ROWS)
        self.assertEqual(self.run_(RuntimeError("influx")), ROWS)


if __name__ == "__main__":
    unittest.main()
