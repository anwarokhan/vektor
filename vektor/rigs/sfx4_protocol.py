"""SFX4 serial protocol (from SFX4 Motion 1.0.1 app/motion.py, MIT; cueing class removed).

Defaults follow a stock SFX-100 build: the drives' pulse multiplier P98 = 20 gives 100 pulses per mm on a
5 mm ball screw, and the SFX-100 starting speed limit of 1200 rpm (P51) is 100 mm/s. The firmware in
firmware/SFX4 accepts up to PULSE_LIMIT pulses a second per actuator, so 100 mm/s fits at 100 pulses/mm."""
from dataclasses import dataclass, asdict
from decimal import Decimal, ROUND_DOWN
import math,struct

PULSE_LIMIT=10000  # pulses/s per actuator; must match MotionCore.h valid()

def finite(values):
    return all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in values)

def clamp(x,lo,hi): return min(hi,max(lo,x))

def f32(x):
    """Round to IEEE single precision, as the ESP32 firmware stores every value."""
    return struct.unpack('<f',struct.pack('<f',x))[0]

def firmware_valid(c):
    """MotionCore.h valid(), evaluated in float32 on the values the firmware parses
    from the !CFG text, so the app never accepts a configuration the controller rejects."""
    try:
        L,W,T,M,C,P,V,A,H,R,Q=(f32(float(format(x,'.9g'))) for x in list(asdict(c).values())[:11])
    except (OverflowError,ValueError,TypeError):return False
    return (100<=L<=5000 and 100<=W<=5000 and 10<=T<=500 and M>=1 and M<T/2
        and C>M and C<f32(T-M) and 1<=P<=100000 and V>0 and f32(V*P)<=PULSE_LIMIT
        and 0<A<=2000 and 0<H<=T/2 and 0<R<=10 and 0<Q<=10)

def wire(x):
    """Five-decimal text for a frame value, truncated toward zero. Rounding to nearest
    could carry a pose clamped to its limit past the firmware's float32 limit, so the
    controller rejected full-deflection frames and timed out."""
    return str(Decimal(x).quantize(Decimal('0.00001'),rounding=ROUND_DOWN))

@dataclass
class Config:
    length: float=1000
    width: float=600
    travel: float=100
    margin: float=5
    center: float=50
    pulses_per_mm: float=100
    max_velocity: float=100
    max_acceleration: float=50
    heave: float=20
    roll: float=4
    pitch: float=4
    invert: int=0
    calibrated: bool=False

    def validate(self):
        v=list(asdict(self).values())[:11]
        okay=finite(v) and 100<=self.length<=5000 and 100<=self.width<=5000
        okay=okay and 10<=self.travel<=500 and 1<=self.margin<self.travel/2
        okay=okay and self.margin<self.center<self.travel-self.margin
        okay=okay and 1<=self.pulses_per_mm<=100000 and self.max_velocity>0
        okay=okay and self.max_velocity*self.pulses_per_mm<=PULSE_LIMIT
        okay=okay and 0<self.max_acceleration<=2000 and 0<self.heave<=self.travel/2
        okay=okay and 0<self.roll<=10 and 0<self.pitch<=10
        okay=okay and type(self.invert) is int and 0<=self.invert<=15 and type(self.calibrated) is bool
        okay=okay and firmware_valid(self)
        if not okay: raise ValueError(f'Invalid geometry/limits; velocity × pulses/mm must be at most {PULSE_LIMIT} pulses/s.')
        return self

    def command(self):
        self.validate()
        values=list(asdict(self).values())
        values[-1]=int(values[-1])
        return '!CFG,'+','.join(format(x,'.9g') for x in values)+'\n'

def corners(c,h,roll,pitch):
    c.validate()
    if not finite((h,roll,pitch)) or abs(h)>c.heave+1e-6 or abs(roll)>c.roll+1e-6 or abs(pitch)>c.pitch+1e-6:
        raise ValueError('Pose exceeds configured axis range.')
    r=c.width/2*math.tan(math.radians(roll))
    p=c.length/2*math.tan(math.radians(pitch))
    delta=[h+p-r,h+p+r,h-p-r,h-p+r]
    scale=1.0
    for d in delta:
        if d>0: scale=min(scale,(c.travel-c.margin-c.center)/d)
        if d<0: scale=min(scale,(c.margin-c.center)/d)
    return [c.center+d*scale for d in delta],scale

def crc16(data):
    crc=0xffff
    for b in data:
        crc^=b<<8
        for _ in range(8): crc=((crc<<1)^0x1021)&0xffff if crc&0x8000 else (crc<<1)&0xffff
    return crc

def frame(seq,pose):
    if type(seq) is not int or not 0<=seq<=0xffffffff or len(pose)!=3 or not finite(pose):
        raise ValueError('Invalid motion frame.')
    body=(str(seq)+','+','.join(wire(x) for x in pose)).encode('ascii')
    return b'@'+body+f'*{crc16(body):04X}\n'.encode('ascii')

def parse_frame(packet):
    """Host-side protocol decoder for replay/testing; firmware validates independently."""
    text=packet.decode('ascii').rstrip('\n')
    if not text.startswith('@') or text.count('*')!=1: raise ValueError('Framing')
    body,check=text[1:].split('*')
    if len(check)!=4 or any(x not in '0123456789ABCDEF' for x in check) or crc16(body.encode())!=int(check,16):
        raise ValueError('CRC')
    v=body.split(',')
    if len(v)!=4 or not v[0].isdigit(): raise ValueError('Fields')
    seq=int(v[0]);pose=tuple(map(float,v[1:]))
    if not 0<=seq<=0xffffffff or not finite(pose): raise ValueError('Values')
    return seq,pose

