"""Offline serial-protocol simulator. It never opens a device or generates pulses."""
import time
from .sfx4_protocol import Config,parse_frame,corners

class Simulator:
    def __init__(self):
        self.config=Config();self.armed=False;self.referenced=False;self.positions=[50.]*4
        self.output=bytearray();self.reason='OFFLINE SIMULATION';self.last=time.monotonic();self.seq=None
        self.input=bytearray()
    def emit(self,s):self.output.extend((s+'\n').encode())
    def write(self,data):
        if isinstance(data,str):data=data.encode('ascii')
        self.input.extend(data)
        while b'\n' in self.input:
            line,_,self.input=self.input.partition(b'\n')
            text=line.decode('ascii')
            try:
                if text.startswith('!CFG,'):
                    if self.armed:raise ValueError('stop before configuration')
                    v=list(map(float,text[5:].split(',')))
                    if len(v)!=13:raise ValueError('configuration')
                    if v[-2]!=int(v[-2]) or v[-1] not in (0,1):raise ValueError('configuration flags')
                    c=Config(**dict(zip(Config.__dataclass_fields__,v)))
                    c.invert=int(v[-2]);c.calibrated=bool(v[-1]);c.validate()
                    self.config=c;self.armed=self.referenced=False;self.emit('OK,CFG')
                elif text.startswith('!REF,'):
                    h=float(text[5:])
                    if self.armed or not self.config.margin<=h<=self.config.travel-self.config.margin:raise ValueError('reference')
                    self.positions=[h]*4;self.referenced=True;self.emit('OK,REF')
                elif text=='!ARM':
                    if not self.config.calibrated or not self.referenced:raise ValueError('calibration/reference required')
                    self.armed=True;self.seq=None;self.last=time.monotonic();self.emit('OK,ARM')
                elif text=='!STOP':self.armed=False;self.emit('OK,STOP')
                elif text=='!HELLO':self.emit('SFX4,1.0.2,OFFLINE_SIMULATOR')
                elif text=='!STATUS':
                    self.emit('STATUS,0,%d,%d,%d,1,0,%s,OFFLINE SIMULATION'%(self.armed,self.referenced,self.config.calibrated,','.join(f'{x:.3f}' for x in self.positions)))
                elif text=='!LEGACY,0':
                    if self.armed:raise ValueError('stop before protocol change')
                    self.emit('OK,LEGACY')
                elif text.startswith('@'):
                    seq,pose=parse_frame(line+b'\n')
                    if self.seq is not None and not 0<((seq-self.seq)&0xffffffff)<0x80000000:raise ValueError('old sequence')
                    positions,_=corners(self.config,*pose);self.seq=seq
                    if self.armed:self.positions=positions;self.last=time.monotonic()
                else:raise ValueError('unknown command')
            except (ValueError,UnicodeError,OverflowError) as e:self.emit('ERR,'+str(e))
    def read(self):
        if self.armed and time.monotonic()-self.last>.25:self.armed=False;self.reason='INPUT TIMEOUT'
        out=bytes(self.output);self.output.clear();return out
    def close(self):self.armed=False
