// Four linear actuators on Knaufinator's original ESP32/MCP23S17 board.
// New implementation; original wiring/protocol attribution is in THIRD_PARTY.md.
#include <Arduino.h>
#include <SPI.h>
#include <Preferences.h>
#include "MotionCore.h"
#ifndef SFX4_HARDWARE_OUTPUTS
#define SFX4_HARDWARE_OUTPUTS 0
#endif
using namespace sfx4;
constexpr int CS=15, MOSI_PIN=13, MISO_PIN=12, SCK_PIN=14, PAUSE_PIN=22;
constexpr uint32_t TIMEOUT_MS=250;
SPIClass bus(HSPI);
Preferences prefs;
SemaphoreHandle_t stateLock;
Config config;
Planner planner;
float target[4]={50,50,50,50};
int32_t emitted[4]={};
bool referenced=false,armed=false,legacyMode=false,ioOK=false,sequenceValid=false;
uint32_t lastFrameMS=0,lastSequence=0,rejected=0;
char reason[40]="BOOT: reference required";
char input[192];size_t inputSize=0;bool overflow=false;

void writeByte(uint8_t reg,uint8_t value) {
    bus.beginTransaction(SPISettings(4000000,MSBFIRST,SPI_MODE0));
    digitalWrite(CS,LOW);bus.transfer(0x40);bus.transfer(reg);bus.transfer(value);
    digitalWrite(CS,HIGH);bus.endTransaction();
}
uint8_t readByte(uint8_t reg) {
    bus.beginTransaction(SPISettings(4000000,MSBFIRST,SPI_MODE0));
    digitalWrite(CS,LOW);bus.transfer(0x41);bus.transfer(reg);uint8_t v=bus.transfer(0);
    digitalWrite(CS,HIGH);bus.endTransaction();return v;
}
void output(uint16_t word) {
#if SFX4_HARDWARE_OUTPUTS
    word&=ACTIVE_MASK;
    bus.beginTransaction(SPISettings(4000000,MSBFIRST,SPI_MODE0));
    digitalWrite(CS,LOW);bus.transfer(0x40);bus.transfer(0x14); // OLATA then OLATB
    bus.transfer(uint8_t(word));bus.transfer(uint8_t(word>>8));
    digitalWrite(CS,HIGH);bus.endTransaction();
#else
    (void)word;
#endif
}
void stopMotion(const char* why,bool loseReference=false) {
    armed=false;sequenceValid=false;planner.hold();
    for(int i=0;i<4;i++) {planner.position[i]=emitted[i]/config.pulsesPerMM;target[i]=planner.position[i];}
    output(0);if(loseReference)referenced=false;
    snprintf(reason,sizeof(reason),"%s",why);
}
void status() {
    Serial.printf("STATUS,%d,%d,%d,%d,%d,%lu,%.3f,%.3f,%.3f,%.3f,%s\n",
        SFX4_HARDWARE_OUTPUTS,armed,referenced,config.calibrated,ioOK,
        (unsigned long)rejected,emitted[0]/config.pulsesPerMM,emitted[1]/config.pulsesPerMM,
        emitted[2]/config.pulsesPerMM,emitted[3]/config.pulsesPerMM,reason);
}
void command(char* s) {
    if(!strcmp(s,"!HELLO")){Serial.printf("SFX4,1.0.2,%s\n",SFX4_HARDWARE_OUTPUTS?"HARDWARE":"BENCH_NO_OUTPUTS");return;}
    if(!strcmp(s,"!STATUS")){status();return;}
    if(!strcmp(s,"!STOP")){stopMotion("STOP");Serial.println("OK,STOP");return;}
    if(!strncmp(s,"!CFG,",5)) {
        if(armed){Serial.println("ERR,stop before configuration");return;}
        Config candidate;
        if(!parseConfig(s+5,candidate)){Serial.println("ERR,invalid calibration or pulse rate above 10000 Hz");return;}
        stopMotion("CONFIG: reference required",true);config=candidate;planner.reset(config.center);
        for(int i=0;i<4;i++){target[i]=config.center;emitted[i]=lroundf(config.center*config.pulsesPerMM);}
        prefs.putString("cfg",s+5);Serial.println("OK,CFG");return;
    }
    if(!strncmp(s,"!LEGACY,",8)) {
        if(armed){Serial.println("ERR,stop before protocol change");return;}
        if(strcmp(s+8,"0")&&strcmp(s+8,"1")){Serial.println("ERR,legacy must be 0 or 1");return;}
        legacyMode=s[8]=='1';Serial.println("OK,LEGACY");return;
    }
    if(!strncmp(s,"!REF,",5)) {
        float h[1];
        if(armed||!numbers(s+5,h,1)||h[0]<config.margin||h[0]>config.travel-config.margin){Serial.println("ERR,invalid reference or still armed");return;}
        if(digitalRead(PAUSE_PIN)==LOW){Serial.println("ERR,pause input active");return;}
        planner.reset(h[0]);for(int i=0;i<4;i++){emitted[i]=lroundf(h[0]*config.pulsesPerMM);target[i]=h[0];}
        referenced=true;snprintf(reason,sizeof(reason),"REFERENCE SET");Serial.println("OK,REF");return;
    }
    if(!strcmp(s,"!ARM")) {
        if(!valid(config)||!config.calibrated||!referenced||!ioOK||digitalRead(PAUSE_PIN)==LOW){Serial.println("ERR,arm requires calibration, reference, I/O and released pause");return;}
        armed=true;sequenceValid=false;lastFrameMS=millis();snprintf(reason,sizeof(reason),"ARMED");Serial.println("OK,ARM");return;
    }
    Serial.println("ERR,unknown command");
}
void frame(char* s) {
    xSemaphoreTake(stateLock,portMAX_DELAY);
    if(*s=='!'){command(s);xSemaphoreGive(stateLock);return;}
    float next[4];uint32_t seq=0;
    bool okay=legacyMode?legacy(s,config,next):poseFrame(s,config,seq,next);
    if(okay&&!legacyMode&&sequenceValid&&int32_t(seq-lastSequence)<=0)okay=false;
    if(okay) {
        if(!legacyMode){lastSequence=seq;sequenceValid=true;}
        // Disarmed input never changes the position target and never auto-arms.
        if(armed){for(int i=0;i<4;i++)target[i]=next[i];lastFrameMS=millis();}
    } else rejected++;
    xSemaphoreGive(stateLock);
}
void byteIn(char c) {
    bool end=c=='\n'||c=='X';
    if(c=='\r')return;
    if(end){if(!overflow&&inputSize){input[inputSize]=0;frame(input);}else if(overflow){xSemaphoreTake(stateLock,portMAX_DELAY);rejected++;xSemaphoreGive(stateLock);}inputSize=0;overflow=false;return;}
    if(inputSize+1<sizeof(input)&&!overflow)input[inputSize++]=c;else overflow=true;
}
void motionTask(void*) {
    TickType_t wake=xTaskGetTickCount();uint32_t previous=micros();
    for(;;) {
        vTaskDelayUntil(&wake,pdMS_TO_TICKS(1));
        uint32_t now=micros();float dt=(now-previous)*1e-6f;previous=now;
        xSemaphoreTake(stateLock,portMAX_DELAY);
        if(digitalRead(PAUSE_PIN)==LOW) {
            if(armed||referenced)stopMotion("PAUSE: reference required",true);
        } else if(armed && uint32_t(millis()-lastFrameMS)>TIMEOUT_MS)stopMotion("INPUT TIMEOUT");
        else if(armed && (dt<=0||dt>0.02f))stopMotion("SCHEDULER OVERRUN");
        if(armed) {
            planner.update(config,target,dt);
            int delta[4];int batches=0;
            for(int i=0;i<4;i++) {
                float exact=planner.position[i]*config.pulsesPerMM;
                int32_t goal=lroundf(exact);
                // 3/4-pulse hysteresis: sub-pulse jitter in the target cannot toggle
                // a step back and forth (with a DIR reversal) on a stationary rig.
                if(goal!=emitted[i] && fabsf(exact-float(emitted[i]))<0.75f) goal=emitted[i];
                delta[i]=int(goal-emitted[i]);batches=max(batches,abs(delta[i]));
            }
            if(batches>16)stopMotion("PULSE BUDGET EXCEEDED");
            else if(batches) {
                uint16_t dirs=directionWord(delta,config.invert);output(dirs);
                delayMicroseconds(10); // explicit direction setup; no reliance on SPI gap
                for(int n=0;n<batches;n++) {
                    if(digitalRead(PAUSE_PIN)==LOW){stopMotion("PAUSE: reference required",true);break;}
                    uint16_t high=dirs;
                    for(int i=0;i<4;i++)if(n<abs(delta[i]))high|=1u<<i;
                    output(high);
                    for(int i=0;i<4;i++)if(n<abs(delta[i]))emitted[i]+=delta[i]>0?1:-1;
                    delayMicroseconds(10);output(dirs);delayMicroseconds(10);
                }
            }
        }
        xSemaphoreGive(stateLock);
    }
}
void setup() {
    Serial.begin(115200);pinMode(PAUSE_PIN,INPUT_PULLUP);
    stateLock=xSemaphoreCreateMutex();prefs.begin("sfx4",false);
    String saved=prefs.getString("cfg","");Config loaded;
    if(saved.length()&&parseConfig(saved.c_str(),loaded))config=loaded;
    planner.reset(config.center);
    for(int i=0;i<4;i++){target[i]=config.center;emitted[i]=lroundf(config.center*config.pulsesPerMM);}
#if SFX4_HARDWARE_OUTPUTS
    pinMode(CS,OUTPUT);digitalWrite(CS,HIGH);bus.begin(SCK_PIN,MISO_PIN,MOSI_PIN,CS);
    // Original board address 0; BANK=0, sequential register writes enabled, HAEN=1.
    writeByte(0x0A,0x08);output(0);writeByte(0x00,0x00);writeByte(0x01,0xF0);
    ioOK=(readByte(0x0A)==0x08 && readByte(0x00)==0x00 && readByte(0x01)==0xF0);
#else
    ioOK=true; // no SPI or motor GPIO writes in bench firmware
#endif
    xTaskCreatePinnedToCore(motionTask,"sfx4-motion",6144,nullptr,3,nullptr,1);
    Serial.printf("SFX4,1.0.2,%s\n",SFX4_HARDWARE_OUTPUTS?"HARDWARE":"BENCH_NO_OUTPUTS");
}
void loop() {
    int budget=256;while(Serial.available()&&budget-->0)byteIn(char(Serial.read()));
    delay(1);
}
