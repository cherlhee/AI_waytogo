



# RTAB-Map: Normal Operating Procedure

For your current system (**Jetson Nano + ROS Melodic + RealSense D435 + RTAB-Map 0.20.23**), follow this procedure whenever you want to generate a map.

You do not need to reinstall any software.

## 1. Terminal 1 — Start ROS Master

```
roscore
```

Keep this terminal running.

## 2. Terminal 2 — Start RealSense D435

```
roslaunch realsense2_camera rs_camera.launch \
    align_depth:=true \
    enable_sync:=true \
    color_width:=640 \
    color_height:=480 \
    color_fps:=15 \
    depth_width:=640 \
    depth_height:=480 \
    depth_fps:=15
```

Wait until the camera initialization is complete.

## 3. Terminal 3 — Check camera images

```
rqt_image_view
```

Check both image topics:

|Topic|Description|
|---|---|
|`/camera/color/image_raw`|RGB image|
|`/camera/aligned_depth_to_color/image_raw`|Depth image|

If both images are working, close `rqt_image_view` to reduce CPU usage.

## 4. Terminal 4 — Start RTAB-Map

Before executing this command, point the camera toward stationary furniture approximately 1–3 meters away.

```
roslaunch rtabmap_ros rtabmap.launch \
    rtabmap_args:="--delete_db_on_start" \
    rgb_topic:=/camera/color/image_raw \
    depth_topic:=/camera/aligned_depth_to_color/image_raw \
    camera_info_topic:=/camera/color/camera_info \
    frame_id:=camera_link \
    approx_sync:=true \
    visual_odometry:=true \
    rtabmapviz:=true \
    rviz:=false
```

**Important:** `--delete_db_on_start` deletes the previous mapping database. Remove this argument if you want to preserve your existing map.

## 5. Check RTAB-Map visualization

The RTAB-Map GUI should open automatically.

|Window|Normal operation|
|---|---|
|Loop Closure Detection|Upper image updates periodically|
|New ID|Number increases during mapping|
|Odometry|Lower image updates continuously|
|3D Map|Point cloud gradually expands|
|Loop Closure comparison|Black until a previous location is recognized|

Check the odometry background color.

|Background|Status|
|---|---|
|Normal|Tracking successfully|
|Dark yellow|Insufficient matched features|
|Dark red|Odometry lost|

**Do not start moving the camera while the odometry background is dark red.**

## 6. Start mapping

Move the camera according to the following sequence:

```
        Starting position
                │
                ▼
      Keep still for 3–5 seconds
                │
                ▼
         Move forward slowly
                │
                ▼
         Rotate camera slowly
                │
                ▼
         Explore the room
                │
                ▼
      Return to starting position
                │
                ▼
           Loop closure
```

During mapping, avoid rapid movements, moving people, blank walls and objects that are too close to the camera.

## 7. Terminal 5 — Display map using RViz

```
rviz
```

Configure the following displays:

|RViz parameter|Value|
|---|---|
|Fixed Frame|`map`|
|Map|`/rtabmap/grid_map`|
|PointCloud2|`/rtabmap/cloud_map`|
|Odometry|`/rtabmap/odom`|
|TF|Enabled|
|PointCloud2 Style|Points|
|Color Transformer|RGB8|

For Jetson Nano, running both RViz and RTAB-Map visualization simultaneously may cause slow processing. Initially, use only one visualization program.

## 8. Check normal operation

```
rostopic hz /camera/color/image_raw
```

```
rostopic hz /camera/aligned_depth_to_color/image_raw
```

```
rostopic hz /rtabmap/odom
```

```
rostopic hz /rtabmap/info
```

|Topic|Expected frequency|
|---|--:|
|RGB image|Approximately 15 Hz|
|Depth image|Approximately 15 Hz|
|Odometry|Up to 15 Hz|
|RTAB-Map info|Approximately 1 Hz during active mapping|

Actual frequencies depend on Jetson Nano processing performance.

## 9. Save the map

```
mkdir -p ~/maps
```

```
rosrun map_server map_saver \
    -f ~/maps/room_map \
    map:=/rtabmap/grid_map
```

Generated files:

```
~/maps/room_map.pgm
~/maps/room_map.yaml
```

The RTAB-Map database is normally saved automatically at:

```
~/.ros/rtabmap.db
```

Stop RTAB-Map normally using `Ctrl+C` to allow the database to close properly.

## 10. Daily operating sequence — Summary

|Order|Command|Purpose|
|--:|---|---|
|1|`roscore`|Start ROS|
|2|`roslaunch realsense2_camera rs_camera.launch ...`|Start camera|
|3|`rqt_image_view`|Verify camera images|
|4|`roslaunch rtabmap_ros rtabmap.launch ...`|Start SLAM|
|5|Move camera slowly|Generate map|
|6|`rviz`|Display map|
|7|`rosrun map_server map_saver ...`|Save 2D map|
|8|`Ctrl+C`|Stop RTAB-Map, camera, then ROS Master|

For your current system, the most important checks are **valid visual odometry, increasing New ID, and an expanding map**. Your previous screenshot showed odometry loss, so successful camera image reception alone is not sufficient to confirm normal SLAM operation.



Start ROS Master first, then run the RealSense camera driver.

## Step 1. Terminal 1 — Start ROS Master

```
source /opt/ros/melodic/setup.bash
roscore
```

Expected output:

```
started core service [/rosout]
```

**Keep this terminal open. Do not press Ctrl+C.**

## Step 2. Terminal 2 — Start RealSense D435

Open a new terminal (`Ctrl+Alt+T`).

```
source /opt/ros/melodic/setup.bash
```

```
roslaunch realsense2_camera rs_camera.launch \
    align_depth:=true \
    enable_sync:=true \
    color_width:=640 \
    color_height:=480 \
    color_fps:=15 \
    depth_width:=640 \
    depth_height:=480 \
    depth_fps:=15
```

Keep this terminal open as well.







[ INFO] [1796154222.228498031]: [ WARN] [1796154222.248742265]: Device 1/1 failed with exception: failed to set power state [ERROR] [1796154222.248838308]: The requested device with is NOT found. Will Try again. 01/12 14:43:42,247 ERROR [547692188032] (handle-libusb.h:51) failed to open usb interface: 0, error: RS2_USB_STATUS_ACCESS 01/12 14:43:42,247 ERROR [547708973440] (sensor.cpp:572) acquire_power failed: failed to set power state 01/12 14:43:42,248 WARNING [547708973440] (rs.cpp:310) null pointer passed for argument "device"

The RealSense ROS driver is now running, but it cannot access the D435 camera because of a likely **USB permission problem**.

The important error is:

`failed to open usb interface: 0 error: RS2_USB_STATUS_ACCESS`

The failed to set power state error is likely a consequence of this USB access failure.

## 1. Install RealSense udev rules

Stop the running camera node by pressing Ctrl+C.

Download the USB permission rules compatible with your librealsense 2.50.0:

```
sudo wget https://raw.githubusercontent.com/IntelRealSense/librealsense/v2.50.0/config/99-realsense-libusb.rules -O /etc/udev/rules.d/99-realsense-libusb.rules
```

## 2. Reload USB permission rules

```
sudo udevadm control --reload-rules
sudo udevadm trigger
```

## 3. Reconnect the D435 camera

Physically disconnect the USB cable, wait approximately 5 seconds, and reconnect it.

Check the connection:

```
lsusb
```

You should see:

`8086:0b07 Intel Corp.`

## 4. Launch the RealSense camera again

```
roslaunch realsense2_camera rs_camera.launch \
    align_depth:=true \
    enable_sync:=true
```

If successful, the driver should start publishing RGB and depth images.

## 5. Check camera topics

Open another terminal:

```
rostopic list
```

Expected topics:

`/camera/color/image_raw /camera/color/camera_info /camera/depth/image_rect_raw /camera/aligned_depth_to_color/image_raw`

## 6. If the error persists

Check USB device permissions:

```
ls -l /dev/bus/usb/002/
```

Also check USB connection speed:

```
lsusb -t
```

For USB 3.0, the camera should normally show 5000M.

## Current system status

|Component|Status|
|---|---|
|Jetson Nano|✅ Ready|
|ROS Melodic|✅ Installed|
|RTAB-Map 0.20.23|✅ Installed|
|librealsense 2.50.0|✅ Installed|
|RealSense ROS driver|✅ Running|
|D435 USB detection|✅ Detected|
|USB access permission|❌ Likely problem|
|RGB-D image acquisition|Pending|
|RTAB-Map SLAM|Pending|

**Do not reinstall librealsense or RTAB-Map.** First, apply the udev rules and reconnect the camera.

USB permissions are the most likely cause based on RS2_USB_STATUS_ACCESS, although USB power, cable and driver compatibility issues have not yet been ruled out.


## 5. First, execute these commands

Before installing anything, check the existing SDK:

```
dpkg -l | grep librealsense
```

```
rs-enumerate-devices
```

```
realsense-viewer
```

Please show me the results. Since Jetson Nano uses an older JetPack and ROS Melodic environment, we should check the existing SDK version before installing a new driver to avoid compatibility problems.




top:~$ rospack list | grep realsense
realsense2_camera /opt/ros/melodic/share/realsense2_camera
jcradar@jcradar-desktop:~$ 



## 3. Install RealSense ROS driver

```
sudo apt update
sudo apt install ros-melodic-realsense2-camera
```

After installation:

```
source /opt/ros/melodic/setup.bash
rospack list | grep realsense
```

Expected output:

```
realsense2_camera /opt/ros/melodic/share/realsense2_camera
```

If the package is unavailable, we will need to install a compatible legacy driver from source.



## 2. Check RealSense SDK installation

Execute:

```
dpkg -l | grep librealsense
```

Also try:

```
realsense-viewer
```

And:

```
rs-enumerate-devices
```

If these commands work, the RealSense SDK may already be installed.



$ source /opt/ros/melodic/setup.bash
jcradar@jcradar-desktop:~$ rospack list | grep rtabmap
rtabmap /opt/ros/melodic/share/rtabmap
rtabmap_ros /opt/ros/melodic/share/rtabmap_ros
jcradar@jcradar-desktop:~$ 



 rospack list | grep -i orb



### 3. Check the installed version

```
dpkg -l | grep rtabmap
```

If installed through `apt`, you should see packages such as:

```
ros-melodic-rtabmap
```




### 2. Check all RTAB-Map packages


```
rospack list | grep rtabmap
```

You may see:

```
rtabmap_ros /opt/ros/melodic/share/rtabmap_ros
```



### 1. Check whether RTAB-Map is installed

```
source /opt/ros/melodic/setup.bash
rospack find rtabmap_ros
```
If installed, you should see a path such as:

```
/opt/ros/melodic/share/rtabmap_ros
```

## 2. Check the installed version

```
rosversion rtabmap_ros
```



## 1. Check the installation path

```
rospack find rtabmap_ros
```
