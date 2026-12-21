import json
import unittest

from rock4d_follow.policy import Detection, Target, remaining_ns, velocity


class PolicyTest(unittest.TestCase):
    def test_direction_and_deadband(self):
        self.assertGreater(velocity(Target(0.38, 0.1, 0.9))[1], 0)
        self.assertLess(velocity(Target(0.62, 0.1, 0.9))[1], 0)
        self.assertEqual(velocity(Target(0.5, 0.1, 0.9)), (0.1, 0.0, "tracking"))
        self.assertEqual(velocity(Target(0.1, 0.1, 0.9))[0], 0.0)

    def test_missing_near_and_low_confidence(self):
        for target in (None, Target(0.3, 0.31, 0.9), Target(0.3, 0.1, 0.2)):
            self.assertEqual(velocity(target)[:2], (0.0, 0.0))

    def test_invalid_detection(self):
        for width in (0, -0.1, 2, float("nan"), float("inf")):
            data = json.dumps({"captured_ns": 10,
                               "target": {"center_x": 0.5, "width": width, "confidence": 0.8}})
            with self.subTest(width=width), self.assertRaises(ValueError):
                Detection.parse(data)

    def test_lease_does_not_refresh_from_stale_or_future_stamp(self):
        self.assertEqual(remaining_ns(100, 40, 103), 37)
        self.assertEqual(remaining_ns(100, 40, 140), 0)
        self.assertEqual(remaining_ns(100, 40, 99), 0)


if __name__ == "__main__":
    unittest.main()
