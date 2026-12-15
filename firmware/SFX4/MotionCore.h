#pragma once
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <cstdio>

namespace sfx4 {
constexpr int ACTUATORS = 4;
constexpr uint16_t ACTIVE_MASK = 0x03CF; // STEP 0..3, DIR 6..9 only.
constexpr uint16_t UNUSED_MOTOR_MASK = (1u<<4)|(1u<<5)|(1u<<10)|(1u<<11);
// Most step pulses a second per actuator. 10 a millisecond at most, inside the 16-pulse budget
// of each 1 ms motion tick. 100 mm/s at 100 pulses/mm, the stock SFX-100 starting speed.
constexpr float PULSE_LIMIT = 10000.0f;
constexpr float PI_VALUE = 3.14159265358979323846f;
struct Config {
    float length=1000, width=600, travel=100, margin=5, center=50;
    float pulsesPerMM=100, maxVelocity=100, maxAcceleration=50;
    float heave=10, roll=1, pitch=1;
    unsigned invert=0;
    bool calibrated=false;
};
inline bool valid(const Config& c) {
    const float a[]={c.length,c.width,c.travel,c.margin,c.center,c.pulsesPerMM,
        c.maxVelocity,c.maxAcceleration,c.heave,c.roll,c.pitch};
    for(float x:a) if(!std::isfinite(x)) return false;
    return c.length>=100 && c.length<=5000 && c.width>=100 && c.width<=5000
        && c.travel>=10 && c.travel<=500 && c.margin>=1 && c.margin<c.travel/2
        && c.center>c.margin && c.center<c.travel-c.margin
        && c.pulsesPerMM>=1 && c.pulsesPerMM<=100000
        && c.maxVelocity>0 && c.maxVelocity*c.pulsesPerMM<=PULSE_LIMIT
        && c.maxAcceleration>0 && c.maxAcceleration<=2000
        && c.heave>0 && c.heave<=c.travel/2 && c.roll>0 && c.roll<=10
        && c.pitch>0 && c.pitch<=10 && c.invert<=15;
}
inline bool numbers(const char* text,float* out,int count) {
    const char* p=text;
    for(int i=0;i<count;i++) {
        if(!*p || *p==' ' || *p=='\t') return false;
        char* end=nullptr; out[i]=std::strtof(p,&end);
        if(end==p || !std::isfinite(out[i])) return false;
        if(i+1<count) { if(*end!=',') return false; p=end+1; }
        else if(*end) return false;
    }
    return true;
}
inline bool parseConfig(const char* text,Config& c) {
    float v[13]; if(!numbers(text,v,13)) return false;
    if(v[11]!=std::floor(v[11]) || v[12]!=std::floor(v[12]) || v[12]<0 || v[12]>1) return false;
    Config n; n.length=v[0];n.width=v[1];n.travel=v[2];n.margin=v[3];n.center=v[4];
    n.pulsesPerMM=v[5];n.maxVelocity=v[6];n.maxAcceleration=v[7];
    n.heave=v[8];n.roll=v[9];n.pitch=v[10];
    if(v[11]<0 || v[11]>15) return false;
    n.invert=(unsigned)v[11];n.calibrated=v[12]==1;
    if(!valid(n)) return false;
    c=n; return true;
}
inline float maxAbs(const float v[4]) {
    float m=0; for(int i=0;i<4;i++) m=std::fmax(m,std::fabs(v[i])); return m;
}
// FL, FR, RL, RR. Positive roll lifts the right; positive pitch lifts the front.
// Heights define a plane over vertical actuator axes. Mountings need lateral compliance.
inline bool mix(const Config& c,float h,float roll,float pitch,float out[4],float* scaleOut=nullptr) {
    if(!valid(c) || !std::isfinite(h)||!std::isfinite(roll)||!std::isfinite(pitch)
        || std::fabs(h)>c.heave || std::fabs(roll)>c.roll || std::fabs(pitch)>c.pitch) return false;
    float r=c.width/2*std::tan(roll*PI_VALUE/180),p=c.length/2*std::tan(pitch*PI_VALUE/180);
    float d[4]={h+p-r,h+p+r,h-p-r,h-p+r};
    float scale=1;
    for(float x:d) {
        if(x>0) scale=std::fmin(scale,(c.travel-c.margin-c.center)/x);
        if(x<0) scale=std::fmin(scale,(c.margin-c.center)/x);
    }
    for(int i=0;i<4;i++) out[i]=c.center+scale*d[i];
    if(scaleOut) *scaleOut=scale;
    return true;
}
inline bool legacy(const char* s,const Config& c,float out[4]) {
    float raw[6];if(!numbers(s,raw,6)) return false;
    for(float x:raw) if(x<0 || x>4095 || x!=std::floor(x)) return false;
    auto n=[](float x){return (x-2047.5f)/2047.5f;};
    // Retain Knaufinator master: surge,sway,heave,pitch,roll,yaw.
    return mix(c,n(raw[2])*c.heave,n(raw[4])*c.roll,n(raw[3])*c.pitch,out);
}
inline uint16_t crc16(const char* s,size_t n) {
    uint16_t crc=0xFFFF;
    for(size_t i=0;i<n;i++) { crc^=uint16_t(uint8_t(s[i]))<<8;
        for(int k=0;k<8;k++) crc=(crc&0x8000)?uint16_t((crc<<1)^0x1021):uint16_t(crc<<1);
    } return crc;
}
inline bool poseFrame(char* s,const Config& c,uint32_t& seq,float out[4]) {
    if(*s!='@') return false;
    char* star=std::strchr(s,'*'); if(!star || std::strlen(star+1)!=4) return false;
    for(const char* p=star+1;*p;p++) if(!((*p>='0'&&*p<='9')||(*p>='A'&&*p<='F'))) return false;
    unsigned checksum=(unsigned)std::strtoul(star+1,nullptr,16);
    if(crc16(s+1,size_t(star-s-1))!=checksum) return false;
    *star=0;
    char* comma=std::strchr(s+1,','); if(!comma) return false;
    if(comma==s+1 || comma-s>11) return false;
    uint64_t accum=0;
    for(char* p=s+1;p<comma;p++) {if(*p<'0'||*p>'9') return false;accum=accum*10+(*p-'0');}
    if(accum>UINT32_MAX) return false;
    float v[3];if(!numbers(comma+1,v,3)) return false;
    if(!mix(c,v[0],v[1],v[2],out)) return false;
    seq=(uint32_t)accum;return true;
}
inline uint16_t directionWord(const int delta[4],unsigned inverted) {
    uint16_t w=0;
    for(int i=0;i<4;i++) if((delta[i]>0)!=bool(inverted&(1u<<i))) w|=1u<<(6+i);
    return w&ACTIVE_MASK;
}
struct Planner {
    float position[4]={},velocity[4]={};
    void reset(float h) {for(int i=0;i<4;i++){position[i]=h;velocity[i]=0;}}
    void hold() {for(float& v:velocity) v=0;}
    void update(const Config& c,const float goal[4],float dt) {
        float error[4],want[4],acc[4];
        for(int i=0;i<4;i++) error[i]=goal[i]-position[i];
        float distance=maxAbs(error);
        // Largest velocity change allowed this tick.
        float step=c.maxAcceleration*dt;
        // Within one tick of the goal and slow enough to stop inside the acceleration
        // limit: land on it exactly. 1.0 used a fixed 0.01 mm/s threshold, which the
        // loop could orbit forever at 0.02-0.03 mm/s after a goal change, toggling a
        // pulse whenever the goal sat near a half-pulse boundary.
        if(distance<=step*dt && maxAbs(velocity)<=step) {
            for(int i=0;i<4;i++){position[i]=goal[i];velocity[i]=0;}return;
        }
        // Discrete-time braking curve: the fastest speed from which the remaining
        // distance can still be covered while slowing by `step` each tick. The
        // continuous sqrt(2*a*d) curve overshot the goal by up to one pulse.
        float brake=step*(std::sqrt(0.25f+2*distance/(step*dt))-0.5f);
        float speed=std::fmin(c.maxVelocity,brake);
        for(int i=0;i<4;i++){want[i]=distance>1e-9f?error[i]/distance*speed:0;acc[i]=(want[i]-velocity[i])/dt;}
        float amax=maxAbs(acc),ratio=amax>c.maxAcceleration?c.maxAcceleration/amax:1;
        for(int i=0;i<4;i++) velocity[i]+=acc[i]*ratio*dt;
        float vmax=maxAbs(velocity);if(vmax>c.maxVelocity) for(float& v:velocity)v*=c.maxVelocity/vmax;
        float fraction=1;
        for(int i=0;i<4;i++) {
            float d=velocity[i]*dt;
            if(d>0)fraction=std::fmin(fraction,(c.travel-c.margin-position[i])/d);
            if(d<0)fraction=std::fmin(fraction,(c.margin-position[i])/d);
        }
        fraction=std::fmax(0.0f,fraction);
        for(int i=0;i<4;i++)position[i]+=velocity[i]*dt*fraction;
        if(fraction<1)hold();
    }
};
}
