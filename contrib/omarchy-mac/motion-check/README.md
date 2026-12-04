# motion-check

Read-only check for `sensors.motion`: accelerometer, gyroscope, lid angle through IIO.

**2026-11-25: working on the motion test kernel** (`wip/j716s-motion-on-daily-20261125`, 7.3.0-g6b87def36ce2): the M5 Pro firmware sends nothing until property 61 (calibration state) is 1; the driver now writes it.
Owner tilt check with `m5pro-motion-test` (GTK 4 app, below), 7/7 steps: the firmware reports the gravity vector, so all three
accelerometer axes are inverted against the IIO convention (raw flat z -9.65, back edge up y -7.4, right side up x -4.8); the driver
now negates them for `apple,t6050-aop-accel` (same branch). The gyroscope already follows the right-hand rule in the standard frame (back up x +62, right up y -72, counter-clockwise z +32 deg/s).

**`m5pro-motion-test`** (`files/usr/local/bin/`, launcher `files/usr/share/applications/m5pro-motion-test.desktop`): live accel/gyro bars,
tilt angles, a bubble level and seven guided steps that pass on their own; results in `~/.cache/m5pro-motion-test.json`, a line per
second in `~/.cache/m5pro-motion-test.log`. It shows the accelerometer as the kernel reports it, so it needs a kernel with the driver's T6050 sign fix (older kernels show flat as z about -9.8).
Installed on the Mac 2026-11-25 (`/usr/local/bin/m5pro-motion-test`, `/usr/share/applications/m5pro-motion-test.desktop`). Undo: delete both.

**Findings (2026-11-24, kernel 7.3.0-g0c6bb36ed14a):**
- IIO has `aop-sensors-als` (8 lux, 2350 K) and `aop-sensors-las` (lid angle 117 degrees, raw 117 x scale 0.01745). Nothing else.
- The AOP firmware announces `accel`, `gyro`, `devmotion6` and `als-temp`: the platform devices `accel.1.auto`, `gyro.2.auto`, `devmotion6.6.auto`, `als-temp.4.auto` exist, but with **no driver and no OF node** (`modalias platform:accel`, not `of:`).
- The drivers are in the kernel as modules and not loaded: `aop_motion` (matches `apple,aop-accel`, `apple,aop-gyro`), `aop_devmotion`, `aop_temp`. They match only on devicetree compatibles.
- The running DT has `als`, `las` and `audio` under `aop@290c00000`, no `accel` or `gyro`. Loading the modules would change nothing.
- The fix is already written: `contrib/pending/peripherals/patches/linux/0002-arm64-dts-apple-t6050-j716s-Describe-the-AOP-sensor-.patch` (adds `accel` and `gyro` children) and `patches/m1n1/0028` (copies the ADT calibration), both unbuilt on the Mac. It needs a new DTB and m1n1 payload: kernel bundle, not mine.
- `iio-sensor-proxy` 3.9-1 is in `extra`, not installed, service inactive. Install it only after the check below shows an accelerometer.

| | |
|---|---|
| Scope | t6050 |
| Installed | `/usr/local/bin/m5pro-motion-check` |
| Install | `sudo contrib/omarchy-mac/install-item.sh motion-check` |
| Undo | `sudo contrib/omarchy-mac/install-item.sh --remove motion-check` |
| Upstream | aurora-silicon/linux (T6050 DT children), per `contrib/pending/peripherals/` |

After a kernel with the DT children boots: `m5pro-motion-check` should print PASS for accel (|a| about 9.81 m/s^2 at rest) and gyro (near 0), then `sudo pacman -S iio-sensor-proxy` and `monitor-sensor` while tilting the machine (undo: `pacman -R iio-sensor-proxy`).
