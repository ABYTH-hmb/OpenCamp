
import struct, time
from rock4d_follow.esp32 import CONFIG, INIT, Link
from wheel_bench import SETTINGS, emit, sample, set_speed
link=Link("auto",usb_cdc=True)
initialized=False
try:
 before=link.check_watchdog()
 s=sample(link)
 time.sleep(.15)
 b=sample(link)
 if s.encoder!=b.encoder or b.rpm!=(0,0):
  raise RuntimeError("wheel feedback is not stationary")
 link.request(INIT)
 link.request(CONFIG,struct.pack(">HH",*SETTINGS))
 initialized=True
 baseline=sample(link)
 start=set_speed(link,(-10,0))
 seen_running=None
 stop_state=None
 while time.monotonic()-start<1.30:
  r=sample(link)
  elapsed=round((r.stamp-start)*1000,1)
  if r.state==3:
   seen_running=elapsed
  if r.state==2 and seen_running is not None:
   stop_state=elapsed
   break
  time.sleep(.025)
 after=link.check_watchdog()
 final=sample(link)
 emit("bench_watchdog_single", last_speed_ns=round(start*1e9), motor_percent=(-10,0),
      last_running_ms=seen_running, first_ready_ms=stop_state,
      watchdog_trips_before=before, watchdog_trips_after=after,
      final_rpm=final.rpm, encoder_delta=[v-u for u,v in zip(baseline.encoder, final.encoder)])
 if stop_state is None or ((after-before)&0xffff)!=1:
  raise RuntimeError("firmware did not report the expected autonomous timeout")
finally:
 try:
  if initialized:
   set_speed(link,(0,0))
 finally:
  link.close()
