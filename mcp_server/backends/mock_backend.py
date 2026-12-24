from .base import RobotBackend
import math
class MockRobotBackend(RobotBackend):
 ACTIONS={'stand','sit','lie_down','pee','shake_hands','shake_hand','bow','nod','wave','boxing','push-up01','moonwalk','kick_ball_left','kick_ball_right'}
 EMOTIONS={'happy':'wave','curious':'nod','excited':'boxing','calm':'sit','sleepy':'lie_down','greeting':'bow','neutral':'stand'}
 def __init__(self): self.posture='stand'; self.last_action=None; self.action_history=[]; self.last_spoken_text=None; self.battery=100
 def run_action(self,action_name,wait=True):
  if action_name not in self.ACTIONS: raise ValueError(f'Unsupported action: {action_name}')
  self.last_action=action_name; self.action_history.append(action_name); self.posture=action_name if action_name in {'stand','sit','lie_down'} else self.posture
  return {'success':True,'action':action_name,'wait':wait}
 def move(self,direction,duration=1.5,speed=5.0):
  if direction not in {'forward','back','turn_left','turn_right','stop'}: raise ValueError(f'Invalid direction: {direction}')
  if not math.isfinite(duration) or not math.isfinite(speed) or duration < 0 or speed < 0: raise ValueError('duration and speed must be finite and non-negative')
  return {'success':True,'direction':direction,'duration':duration,'speed':speed}
 def set_pose(self,roll=0.0,pitch=0.0,yaw=0.0,height=-10.0,x_shift=0.0,run_time=500):
  for k, v in (('roll', roll), ('pitch', pitch), ('yaw', yaw), ('height', height), ('x_shift', x_shift), ('run_time', run_time)):
   if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v): raise ValueError(f'{k} must be a finite number')
  if run_time < 0: raise ValueError('run_time must be non-negative')
  self.pose=dict(roll=roll,pitch=pitch,yaw=yaw,height=height,x_shift=x_shift,run_time=run_time); return {'success':True,'pose':self.pose}
 def go_home(self): self.posture='stand'; return self.run_action('stand')
 def speak(self,text,emotion='neutral'): self.last_spoken_text=text; return {'success':True,'text':text,'emotion':emotion}
 def express_emotion(self,emotion):
  if emotion not in self.EMOTIONS: raise ValueError(f'Invalid emotion: {emotion}')
  return self.run_action(self.EMOTIONS[emotion]) | {'emotion':emotion}
 def get_status(self): return {'posture':self.posture,'last_action':self.last_action,'action_history':list(self.action_history),'last_spoken_text':self.last_spoken_text,'battery':self.battery}
