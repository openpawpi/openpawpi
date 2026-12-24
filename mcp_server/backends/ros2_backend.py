"""ROS2 PuppyPi backend."""
import math, time
from typing import Any, Callable, Dict, Optional
from .base import RobotBackend
class ROS2RobotBackend(RobotBackend):
 ACTIONS={"stand","sit","lie_down","pee","shake_hands","shake_hand","bow","nod","wave","boxing","push-up01","moonwalk","kick_ball_left","kick_ball_right"}; EMOTIONS={"happy":"wave","curious":"nod","excited":"boxing","calm":"sit","sleepy":"lie_down","greeting":"bow","neutral":"stand"}; DIRECTIONS={"forward","back","turn_left","turn_right","stop"}
 def __init__(self,node=None,rclpy_module=None,msg_types:Optional[Dict[str,Any]]=None,sleep_fn:Callable[[float],None]=time.sleep):
  self.sleep_fn=sleep_fn
  if rclpy_module is None: import rclpy as rclpy_module
  self.rclpy=rclpy_module
  if node is None:
   if hasattr(rclpy_module,'ok') and not rclpy_module.ok(): rclpy_module.init()
   node=rclpy_module.create_node('openpawpi_mcp')
  self.node=node
  if msg_types is None:
   from puppy_control_msgs.msg import Pose,Velocity
   from puppy_control_msgs.srv import SetRunActionName
   from std_msgs.msg import Bool,String
   from std_srvs.srv import Empty
   msg_types=locals()
  self.SetRunActionName=msg_types['SetRunActionName']; self.Velocity=msg_types['Velocity']; self.Pose=msg_types['Pose']; self.Empty=msg_types['Empty']; self.String=msg_types['String']; self.Bool=msg_types['Bool']
  self.action_client=node.create_client(self.SetRunActionName,'/puppy_control/runActionGroup'); self.home_client=node.create_client(self.Empty,'/puppy_control/go_home'); self.vel_pub=node.create_publisher(self.Velocity,'/puppy_control/velocity',10); self.pose_pub=node.create_publisher(self.Pose,'/puppy_control/pose',10); self.tts_pub=node.create_publisher(self.String,'/tts_node/tts_text',10); node.create_subscription(self.Bool,'/tts_node/play_finish',lambda _:None,10)
 def run_action(self,action_name,wait=True):
  if action_name not in self.ACTIONS: raise ValueError(f'Unsupported action: {action_name}')
  req=self.SetRunActionName.Request(); req.name=f'{action_name}.d6ac'; req.wait=wait; self.action_client.call_async(req); return {'success':True,'action':action_name,'d6ac':req.name,'wait':wait}
 def move(self,direction,duration=1.5,speed=5.0):
  if direction not in self.DIRECTIONS: raise ValueError(f'Invalid direction: {direction}')
  m=self.Velocity(); m.x=speed if direction=='forward' else -speed if direction=='back' else 0.0; m.y=0.0; m.yaw_rate=math.radians(-30) if direction=='turn_left' else math.radians(30) if direction=='turn_right' else 0.0; self.vel_pub.publish(m)
  if direction!='stop' and duration>0:
   self.sleep_fn(duration); s=self.Velocity(); s.x=s.y=s.yaw_rate=0.0; self.vel_pub.publish(s)
  return {'success':True,'direction':direction,'duration':duration,'speed':speed}
 def set_pose(self,roll=0.0,pitch=0.0,yaw=0.0,height=-10.0,x_shift=0.0,run_time=500):
  m=self.Pose();
  for k,v in locals().items():
   if k not in ('self','m'): setattr(m,k,v)
  self.pose_pub.publish(m); return {'success':True,'pose':{'roll':roll,'pitch':pitch,'yaw':yaw,'height':height,'x_shift':x_shift,'run_time':run_time}}
 def go_home(self): self.home_client.call_async(self.Empty.Request()); return {'success':True}
 def speak(self,text,emotion='neutral'):
  if emotion not in self.EMOTIONS: raise ValueError(f'Invalid emotion: {emotion}')
  m=self.String(); m.data=text; self.tts_pub.publish(m); return {'success':True,'text':text,'emotion':emotion}
 def express_emotion(self,emotion):
  if emotion not in self.EMOTIONS: raise ValueError(f'Invalid emotion: {emotion}')
  return self.run_action(self.EMOTIONS[emotion])|{'emotion':emotion}
 def get_status(self): return {'backend':'ros2'}
