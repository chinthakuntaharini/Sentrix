"""
Which camera gets the next AI pass, and how often (multicam.scheduler).

Time is scripted: these tests prove the sharing rules, not real throughput.
"""

import unittest

from multicam.scheduler import InferenceScheduler


class Wall:
    """A set of cameras delivering frames at a fixed rate on a scripted clock."""

    def __init__(self, live, dead=(), interval=0.25):
        self.now = 100.0
        self.scheduler = InferenceScheduler(clock=lambda: self.now)
        self.scheduler.set_cameras({name: interval for name in list(live) + list(dead)})
        self.seq = {name: 0 for name in live}
        self.seq.update({name: -1 for name in dead})          # never delivered a frame
        self.live = list(live)
        self.passes = {name: 0 for name in self.seq}

    def run(self, seconds, frame_every=3, pass_seconds=0.005):
        """Advance in 10 ms steps; live cameras deliver a frame every `frame_every` steps."""
        for step in range(int(seconds * 100)):
            self.now += 0.01
            if step % frame_every == 0:
                for name in self.live:
                    self.seq[name] += 1
            camera = self.scheduler.next_camera(lambda name: self.seq[name])
            if camera:
                self.scheduler.record(camera, self.seq[camera], pass_seconds)
                self.passes[camera] += 1
        return {name: count / seconds for name, count in self.passes.items()}


class SharingTests(unittest.TestCase):
    def test_one_live_camera_gets_the_whole_budget(self):
        rate = Wall(["gate"]).run(4)["gate"]
        self.assertGreater(rate, 20)                           # far above its 4 passes/s interval

    def test_an_offline_camera_does_not_slow_the_live_one_down(self):
        # A configured camera that delivers nothing (unplugged webcam) used to count as a
        # second camera, which held the working one to its plain interval: 4 passes a second.
        rates = Wall(["gate"], dead=["webcam"]).run(4)
        self.assertGreater(rates["gate"], 20)
        self.assertEqual(rates["webcam"], 0)

    def test_live_cameras_share_the_budget_evenly(self):
        rates = Wall(["a", "b", "c", "d"]).run(4)
        self.assertGreater(min(rates.values()), 5)             # each above its own 4 passes/s
        self.assertLess(max(rates.values()) - min(rates.values()), 1.5)
        self.assertLess(sum(rates.values()), 32)               # within one pass per priority interval

    def test_a_full_wall_keeps_each_cameras_own_interval(self):
        rates = Wall([f"cam{i}" for i in range(12)]).run(4, pass_seconds=0.001)
        self.assertLessEqual(max(rates.values()), 4.3)

    def test_the_selected_camera_still_comes_first(self):
        wall = Wall(["a", "b", "c", "d"])
        wall.scheduler.priority_camera = "c"
        rates = wall.run(4)
        self.assertGreater(rates["c"], 2 * max(rates[name] for name in "abd"))

    def test_without_a_gpu_the_budget_is_smaller(self):
        wall = Wall(["gate"], dead=["webcam"])
        wall.scheduler.priority_interval = InferenceScheduler.CPU_PRIORITY_INTERVAL
        rate = wall.run(4)["gate"]
        self.assertGreater(rate, 8)
        self.assertLessEqual(rate, 10.5)


if __name__ == "__main__":
    unittest.main()
