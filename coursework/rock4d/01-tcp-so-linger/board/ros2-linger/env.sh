export LINGER_PREFIX="$PWD"
export PYTHONHOME="$PWD/usr"
export PYTHONPATH="$PWD/usr/lib/python3/dist-packages:$PWD/ros/lib/python3.10/site-packages:$PWD/ros/local/lib/python3.10/dist-packages"
export AMENT_PREFIX_PATH="$PWD/ros"
export PATH="$PWD/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONUTF8=1
export ROS_VERSION=2 ROS_DISTRO=humble ROS_PYTHON_VERSION=3
export RMW_IMPLEMENTATION="${LINGER_RMW:-rmw_cyclonedds_cpp}"
export FASTRTPS_DEFAULT_PROFILES_FILE="$PWD/udp.xml"
export ROS_LOCALHOST_ONLY=1
export ROS_LOG_DIR="/tmp/ros2-linger-$$"
export CYCLONEDDS_URI="file://$PWD/cyclone.xml"
