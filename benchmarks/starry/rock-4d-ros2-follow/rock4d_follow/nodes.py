"""ROS 2 topics for camera/replay, velocity control and a dry-run base."""
import json
import math
from dataclasses import asdict
from time import monotonic_ns, time_ns

import rclpy
from geometry_msgs.msg import TwistStamped
from rclpy.clock import Clock, ClockType
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from .policy import Detection, NS, log, remaining_ns, velocity

DETECTIONS = "follow/detections"
COMMAND = "follow/cmd_vel"
QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                 durability=DurabilityPolicy.VOLATILE)
MOTION_LIMIT = (0.10, 0.65)


def parse_lease(timeout_ms):
    if not 50 <= timeout_ms <= 1000:
        raise ValueError("timeout must be 50–1000 ms")
    return timeout_ms * 1_000_000


class Controller(Node):
    def __init__(self, timeout_ms, sink=None):
        super().__init__("rock4d_follow_controller")
        self.sink = sink
        self.last_command_ns = 0
        self.lease_ns = parse_lease(timeout_ms)
        self.last_frame = 0
        self.last_motion_ns = None
        self.deadline = None
        self.commands = self.create_publisher(TwistStamped, COMMAND, QOS)
        self.create_subscription(String, DETECTIONS, self.on_detection, QOS)
        self.create_timer(0.02, self.tick, clock=Clock(clock_type=ClockType.STEADY_TIME))

    def publish(self, linear, angular, reason, captured_ns):
        timestamp = time_ns()
        msg = TwistStamped()
        msg.header.stamp.sec, msg.header.stamp.nanosec = divmod(timestamp, NS)
        msg.header.frame_id = "base_link"
        msg.twist.linear.x, msg.twist.angular.z = linear, angular
        self.commands.publish(msg)
        self.last_command_ns = timestamp
        if linear or angular:
            self.last_motion_ns = timestamp
        stop_ms = None
        if self.last_motion_ns is not None and not (linear or angular):
            stop_ms = (timestamp - self.last_motion_ns) / 1e6
            self.last_motion_ns = None
        log("command", captured_ns=captured_ns, command_ns=timestamp,
            linear_x=linear, angular_z=angular, reason=reason, stop_ms=stop_ms)
        if self.sink is not None:
            motors = self.sink.command(linear, angular)
            log("base_uart", command_ns=timestamp, applied_ns=time_ns(), motor_percent=motors,
                linear_x=linear, angular_z=angular, reason=reason)

    def stop(self, reason, captured_ns=None):
        self.deadline = None
        self.publish(0.0, 0.0, reason, captured_ns)

    def on_detection(self, msg):
        try:
            detection = Detection.parse(msg.data)
        except (ValueError, TypeError, KeyError, OverflowError):
            self.stop("invalid_detection")
            return

        now = monotonic_ns()
        remaining = remaining_ns(detection.captured_ns, self.lease_ns, time_ns())
        if detection.captured_ns <= self.last_frame or not remaining:
            return

        self.last_frame = detection.captured_ns
        linear, angular, reason = velocity(detection.target)
        if linear or angular:
            self.deadline = now + remaining
            self.publish(linear, angular, reason, self.last_frame)
        else:
            self.stop(reason, self.last_frame)

    def tick(self):
        if self.deadline is not None and monotonic_ns() >= self.deadline:
            self.stop("camera_timeout", self.last_frame)
        if self.sink is not None:
            self.sink.feedback(self.last_command_ns)


class Base(Node):
    """Dry-run subscriber with an independent lease for replay testing."""
    def __init__(self, timeout_ms):
        super().__init__("rock4d_follow_base")
        self.lease_ns = parse_lease(timeout_ms)
        self.deadline = None
        self.last_command_ns = 0
        self.last_motion_ns = None
        self.create_subscription(TwistStamped, COMMAND, self.on_command, QOS)
        self.create_timer(0.02, self.tick, clock=Clock(clock_type=ClockType.STEADY_TIME))

    def apply(self, linear, angular, reason, command_ns):
        applied_ns = time_ns()
        if linear or angular:
            self.last_motion_ns = applied_ns
        stop_ms = None
        if self.last_motion_ns is not None and not (linear or angular):
            stop_ms = (applied_ns - self.last_motion_ns) / 1e6
            self.last_motion_ns = None
        log("base_mock", command_ns=command_ns, linear_x=linear, angular_z=angular,
            applied_ns=applied_ns, reason=reason, stop_ms=stop_ms)

    def on_command(self, msg):
        stamp = msg.header.stamp.sec * NS + msg.header.stamp.nanosec
        now = monotonic_ns()
        remaining = remaining_ns(stamp, self.lease_ns, time_ns())
        if stamp <= self.last_command_ns or not remaining:
            return
        self.last_command_ns = stamp
        linear, angular = msg.twist.linear.x, msg.twist.angular.z
        limits_ok = (math.isfinite(linear) and math.isfinite(angular)
                     and 0 <= linear <= MOTION_LIMIT[0]
                     and abs(angular) <= MOTION_LIMIT[1])
        if not limits_ok or not (linear or angular):
            self.deadline = None
            self.apply(0.0, 0.0, "command_stop" if limits_ok else "invalid_command", stamp)
            return
        self.deadline = now + remaining
        self.apply(linear, angular, "command", stamp)

    def tick(self):
        if self.deadline is not None and monotonic_ns() >= self.deadline:
            self.deadline = None
            self.apply(0.0, 0.0, "command_timeout", self.last_command_ns)


class DetectionPublisher(Node):
    def __init__(self, name):
        super().__init__(name)
        self.detections = self.create_publisher(String, DETECTIONS, QOS)

    def emit(self, captured_ns, target):
        detection = dict(captured_ns=captured_ns, target=asdict(target) if target else None)
        self.detections.publish(String(data=json.dumps(detection)))
        log("detection", **detection)
