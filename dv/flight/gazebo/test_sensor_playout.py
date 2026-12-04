"""Exercise the live playout clock and a bounded 500 Hz hardware-consumer model."""
import unittest
from unittest.mock import patch

from check_sensor_playout import PERIOD, fifo_trial
from sensor_playout import SensorPlayout


class SensorPlayoutTest(unittest.TestCase):
    def test_relative_clock_mapping_and_late_arrival(self):
        playout = SensorPlayout()
        first = {"deadline_ns": 100, "arrival_ns": 800_000_000}
        second = {"deadline_ns": 100+PERIOD, "arrival_ns": 802_500_000}
        deadline = 800_000_000+playout.reserve_ns
        self.assertEqual(playout.due(first), deadline)
        self.assertEqual(playout.due(second), deadline+PERIOD)
        with (patch("sensor_playout.time.perf_counter_ns", side_effect=[deadline, deadline+PERIOD]),
              patch("sensor_playout.time.sleep") as sleep):
            self.assertEqual(playout.release(second)["playout_due_ns"], deadline+PERIOD)
            sleep.assert_called_once_with(.002)
        with (patch("sensor_playout.time.perf_counter_ns", return_value=deadline+3*PERIOD),
              patch("sensor_playout.time.sleep") as sleep):
            playout.release(second)
            sleep.assert_not_called()

    def test_only_genuine_history_can_bridge_a_source_pause(self):
        def arrivals(block_ns):
            rows = []
            for seq in range(1, 401):
                scheduled = seq*PERIOD
                arrived = (max(scheduled, 200_000_000+block_ns)
                           if 200_000_000 <= scheduled < 200_000_000+block_ns else scheduled)
                rows.append((seq, scheduled, arrived, arrived))
            return rows

        short = arrivals(42_000_000)
        legacy = fifo_trial(short, 10)
        paced = fifo_trial(short, 14, SensorPlayout())
        self.assertGreaterEqual(legacy["longest_empty_run"], 3)
        self.assertEqual((paced["misses"], paced["overflow"]), (0, 0))
        self.assertEqual(paced["consumed"]+paced["final_depth"], len(short))
        longer = fifo_trial(arrivals(110_000_000), 14, SensorPlayout())
        self.assertGreaterEqual(longer["longest_empty_run"], 3)


if __name__ == "__main__":
    unittest.main()
