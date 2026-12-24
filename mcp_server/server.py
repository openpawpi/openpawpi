"""Minimal JSON-RPC MCP stdio server with vision, audio and plugins."""
import base64, json, sys, os
from pathlib import Path
from .backends import create_backend
ACTIONS=['stand','sit','lie_down','pee','shake_hands','shake_hand','bow','nod','wave','boxing','push-up01','moonwalk','kick_ball_left','kick_ball_right']; DIRECTIONS=['forward','back','turn_left','turn_right','stop']; EMOTIONS=['happy','curious','excited','calm','sleepy','greeting','neutral']
def schema(props,required=()): return {'type':'object','properties':props,'required':list(required),'additionalProperties':False}
S={'puppy_see':schema({'question':{'type':'string'}}),'puppy_get_identity':schema({}),'puppy_set_name':schema({'new_name':{'type':'string'},'requester':{'type':'string'}},['new_name','requester']),'puppy_check_permission':schema({'requester':{'type':'string'},'permission':{'type':'string'}},['requester','permission']),'puppy_run_action':schema({'action_name':{'type':'string','enum':ACTIONS},'wait':{'type':'boolean'}},['action_name']),'puppy_move':schema({'direction':{'type':'string','enum':DIRECTIONS},'duration':{'type':'number'},'speed':{'type':'number'}},['direction']),'puppy_set_pose':schema({k:{'type':'number'} for k in ('roll','pitch','yaw','height','x_shift','run_time')}),'puppy_go_home':schema({}),'puppy_speak':schema({'text':{'type':'string'},'emotion':{'type':'string','enum':EMOTIONS}},['text']),'puppy_express_emotion':schema({'emotion':{'type':'string','enum':EMOTIONS}},['emotion']),'puppy_get_status':schema({}),'puppy_recognize_person':schema({'sample_text':{'type':'string'}}),'puppy_enroll_face':schema({'name':{'type':'string'},'role':{'type':'string'},'notes':{'type':'string'},'sample_text':{'type':'string'}},['name']),'puppy_list_people':schema({}),'puppy_enroll_voice':schema({'name':{'type':'string'},'role':{'type':'string'},'preferred_language':{'type':'string'},'notes':{'type':'string'},'wav_base64':{'type':'string'}},['name','wav_base64']),'puppy_recognize_voice':schema({'wav_base64':{'type':'string'}},['wav_base64']),'puppy_list_voices':schema({}),'puppy_list_songs':schema({}),'puppy_play_song':schema({'song_name':{'type':'string'}},['song_name']),'puppy_stop_song':schema({}),'puppy_sing_and_dance':schema({'song_name':{'type':'string'},'action_name':{'type':'string','enum':ACTIONS}},['song_name']),'puppy_reload':schema({'pull_git':{'type':'boolean'}})}
class Server:
 def __init__(self,backend,face_registry=None,camera=None,audio_player=None,plugin_manager=None,workspace_dir=None,camera_mode=None,voice_registry=None,owner_rbac=None):
  self.backend=backend; root=Path(workspace_dir) if workspace_dir else Path('.'); from vision.face_registry import FaceRegistry; from vision.camera import CameraCapture; from audio.player import AudioPlayer; from audio.voice_registry import VoiceRegistry; from brain.owner_rbac import OwnerRBAC; mock=backend.__class__.__name__=='MockRobotBackend'; self.face_registry=face_registry or FaceRegistry(root/'workspace/faces'); self.voice_registry=voice_registry or VoiceRegistry(root/'workspace/voices'); self.owner_rbac=owner_rbac or OwnerRBAC(root/'workspace'); self.camera=camera or CameraCapture(camera_mode if camera_mode else ('mock' if mock else 'auto')); self.audio_player=audio_player or AudioPlayer(root/'workspace/audio','mock' if mock else 'auto')
  if plugin_manager is None:
   try:
    from skills_loader import SkillPluginManager; plugin_manager=SkillPluginManager(root / 'workspace'); plugin_manager.reload()
   except ImportError: pass
  self.plugin_manager=plugin_manager
 def _capture_face_lookup(self, fn):
  is_real = self.backend.__class__.__name__ != 'MockRobotBackend'
  if is_real and hasattr(self.backend, 'set_pose'):
   try:
    import time as _t
    # Hiwonder puppy.py: positive pitch tilts nose UP; +0.36 rad (~20.6 deg) stays inside 23 deg safe limit!
    self.backend.set_pose(pitch=0.36, height=-9.5, x_shift=-0.2, run_time=500)
    _t.sleep(0.55)
   except Exception:
    pass
  try:
   return fn(self.camera.capture_frame())
  finally:
   if is_real and hasattr(self.backend, 'set_pose'):
    try:
     self.backend.set_pose(pitch=0.14, height=-9.8, x_shift=1.0, run_time=350)
    except Exception:
     pass
 def _call(self,n,a):
  core={'puppy_run_action':'run_action','puppy_move':'move','puppy_set_pose':'set_pose','puppy_go_home':'go_home','puppy_speak':'speak','puppy_express_emotion':'express_emotion','puppy_get_status':'get_status'}
  if n in core:return getattr(self.backend,core[n])(**a)
  if n=='puppy_see':
   from vision.scene import describe_frame_gemini
   return describe_frame_gemini(self.camera.capture_frame(), question=a.get('question',''), api_key=os.getenv('GEMINI_API_KEY',''), model=os.getenv('GEMINI_MODEL','gemini-3.5-flash-lite'))
  if n=='puppy_get_identity': return self.owner_rbac.get_identity()
  if n=='puppy_set_name': return self.owner_rbac.set_name(a['new_name'], a['requester'])
  if n=='puppy_check_permission': return self.owner_rbac.check_permission(a['requester'], a['permission'])
  if n=='puppy_recognize_person':
   if 'sample_text' in a: return self.face_registry.recognize(a['sample_text'].encode())
   try: return self._capture_face_lookup(lambda frame: self.face_registry.recognize(frame))
   except ValueError as e: return {'matched': False, 'name': None, 'role': None, 'confidence': 0.0, 'reason': str(e), 'hint': 'Please bring your face closer and lower in front of the camera.'}
  if n=='puppy_enroll_face':
   if 'sample_text' in a: return self.face_registry.enroll(a['name'],a['sample_text'].encode(),a.get('role','guest'),a.get('notes',''))
   return self._capture_face_lookup(lambda frame: self.face_registry.enroll(a['name'],frame,a.get('role','guest'),a.get('notes','')))
  if n=='puppy_list_people':return {'people':self.face_registry.list_people()}
  if n=='puppy_enroll_voice': return self.voice_registry.enroll(a['name'], base64.b64decode(a['wav_base64']), role=a.get('role','guest'), preferred_language=a.get('preferred_language',''), notes=a.get('notes',''))
  if n=='puppy_recognize_voice': return self.voice_registry.recognize(base64.b64decode(a['wav_base64']))
  if n=='puppy_list_voices': return {'speakers':self.voice_registry.list_speakers()}
  if n=='puppy_list_songs':return {'songs':self.audio_player.list_songs()}
  if n=='puppy_play_song':return self.audio_player.play_song(a['song_name'])
  if n=='puppy_stop_song':return self.audio_player.stop()
  if n=='puppy_sing_and_dance':return self.audio_player.sing_and_dance(a['song_name'],action_runner=self.backend.run_action,action_name=a.get('action_name','moonwalk'))
  if n=='puppy_reload':
   if hasattr(self.face_registry,'_load'):self.face_registry._data=self.face_registry._load()
   if hasattr(self.voice_registry,'_load'):self.voice_registry._data=self.voice_registry._load()
   if hasattr(self.owner_rbac,'reload'):self.owner_rbac.reload()
   p=self.plugin_manager.reload(pull_git=a.get('pull_git',False)) if self.plugin_manager else None; return {'identity':self.owner_rbac.get_identity(),'people':self.face_registry.list_people(),'voices':self.voice_registry.list_speakers(),'songs':self.audio_player.list_songs(),'plugins':p}
  if self.plugin_manager and self.plugin_manager.has_tool(n):return self.plugin_manager.call_tool(n,a)
  raise ValueError('unknown tool')
 def handle(self,r):
  if not isinstance(r,dict) or not isinstance(r.get('method'),str):return {'jsonrpc':'2.0','id':r.get('id') if isinstance(r,dict) else None,'error':{'code':-32600,'message':'Invalid Request'}}
  rid,m=r.get('id'),r['method']
  if m=='notifications/initialized':return None
  if m in ('initialize','ping'):result={'protocolVersion':'2024-11-05','capabilities':{'tools':{}},'serverInfo':{'name':'openpawpi','version':'1.0'}} if m=='initialize' else {}
  elif m=='tools/list':
   t=[{'name':n,'description':f'Control PuppyPi: {n}','inputSchema':s} for n,s in S.items()]; emitted=set(S);
   if self.plugin_manager:
    for tool in self.plugin_manager.list_tools():
     name=tool.get('name') if isinstance(tool,dict) else None
     if name and name not in emitted: t.append(tool); emitted.add(name)
   result={'tools':t}
  elif m=='tools/call':
   p=r.get('params',{}); n=p.get('name') if isinstance(p,dict) else None
   if n not in S and not(self.plugin_manager and self.plugin_manager.has_tool(n)):return {'jsonrpc':'2.0','id':rid,'error':{'code':-32602,'message':'Invalid params'}}
   try:result={'content':[{'type':'text','text':json.dumps(self._call(n,p.get('arguments',{})),ensure_ascii=False,default=str)}]}
   except Exception as e:return {'jsonrpc':'2.0','id':rid,'error':{'code':-32602,'message':str(e)}}
  else:return {'jsonrpc':'2.0','id':rid,'error':{'code':-32601,'message':'Method not found'}}
  return {'jsonrpc':'2.0','id':rid,'result':result} if rid is not None else None
def run(backend, camera_mode=None):
 s=Server(backend, camera_mode=camera_mode)
 for line in sys.stdin:
  if not line.strip():continue
  try:
   o=s.handle(json.loads(line))
   if o:print(json.dumps(o,ensure_ascii=False),flush=True)
  except Exception as e:print(json.dumps({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':str(e)}}),flush=True)
