#ifdef ELDER_CODEX_PHONE
#include <Arduino.h>
#include <IWatchdog.h>
#include <string.h>
#include "modem.hpp"

namespace {
using namespace elder;
constexpr uint32_t LinkTimeoutMs = 5000;
constexpr uint32_t RingLimitMs = 20000;
constexpr uint32_t RingRepeatMs = 2700;
constexpr uint32_t ToneReleaseMs = 250;
constexpr uint32_t QueryHoldMs = 750;
constexpr size_t MaxHex = 240;

bool due(uint32_t now, uint32_t when) { return static_cast<int32_t>(now - when) >= 0; }
HardwareSerial cellular(PG9, PG14);

class CellularOutput final : public ModemOutput {
public:
    size_t write(const uint8_t* data, size_t length) override {
        int space = cellular.availableForWrite();
        if (space <= 0) return 0;
        size_t available = static_cast<size_t>(space);
        return cellular.write(data, length < available ? length : available);
    }
};

class Phone {
public:
    void begin() {
        pinMode(USER_BTN, INPUT);
        pinMode(LED_BUILTIN, OUTPUT);
        pinMode(LED_BLUE, OUTPUT);
        digitalWrite(D12, LOW);
        pinMode(D12, OUTPUT);
        Serial.begin(115200);
        cellular.begin(115200);
        modem_.begin(millis());
        IWatchdog.begin(4000000);
    }
    void step() {
        uint32_t now = millis();
        readHost(now);
        readButton(now);
        for (unsigned i = 0; i < 192 && cellular.available(); ++i)
            modem_.feed(static_cast<uint8_t>(cellular.read()), now);
        ModemEvent event{};
        while (modem_.pop(event)) handleModem(event, now);
        if (linked_ && now - lastHost_ >= LinkTimeoutMs) {
            linked_ = false;
            buttonPending_ = false;
            held_ = false;
            stop();
        }
        if (ring_ && now - ringAt_ >= RingLimitMs) {
            stop();
            report("P RING_TIMEOUT", ringId_);
        }
        dispatch(now);
        modem_.tick(now);
        digitalWrite(LED_BUILTIN, linked_ && modem_.ready() ? HIGH : LOW);
        digitalWrite(LED_BLUE, ring_ && (now / 200) % 2 == 0 ? HIGH : LOW);
        IWatchdog.reload();
    }

private:
    CellularOutput output_;
    Modem modem_{output_, Modem::Purpose::DeskAudio};
    char input_[MaxHex + 18]{};  // P SAY <hex> #12345678 plus terminator
    char phrase_[MaxHex + 1]{};
    size_t inputSize_ = 0;
    bool overflow_ = false, linked_ = false;
    bool rawButton_ = false, stableButton_ = false, buttonPending_ = false;
    bool held_ = false;
    bool ring_ = false, toneActive_ = false, toneStarting_ = false, stopQueued_ = true;
    uint32_t lastHost_ = 0, buttonAt_ = 0, pressedAt_ = 0, ringAt_ = 0, nextRing_ = 0, stopRetry_ = 0;
    bool releasingTone_ = false;
    uint32_t toneReleasedAt_ = 0;
    // Keep queued work separate from commands already issued to the modem.
    uint32_t ringId_ = 0, stopId_ = 0, phraseId_ = 0, toneId_ = 0, speechId_ = 0;

    static void report(const char* message, uint32_t id = 0) {
        if (Serial.availableForWrite() < 40) return;
        if (!id) {
            Serial.println(message);
            return;
        }
        char line[40];
        snprintf(line, sizeof(line), "%s #%08lX", message, static_cast<unsigned long>(id));
        Serial.println(line);
    }
    void stop(uint32_t id = 0) {
        if (phrase_[0] && phraseId_) report("P CANCELLED", phraseId_);
        if (stopQueued_ && stopId_ && id && id != stopId_) report("P CANCELLED", stopId_);
        if (!stopQueued_ || id) stopId_ = id;
        ring_ = false;
        phrase_[0] = '\0';
        stopQueued_ = true;
    }
    void readButton(uint32_t now) {
        bool down = digitalRead(USER_BTN) == HIGH;
        if (down != rawButton_) {
            rawButton_ = down;
            buttonAt_ = now;
        }
        if (down != stableButton_ && now - buttonAt_ >= 35) {
            stableButton_ = down;
            if (down && linked_) {
                stop();
                pressedAt_ = now;
                buttonPending_ = true;
            } else if (!down && buttonPending_) {
                buttonPending_ = false;
                report("P BUTTON");
            } else if (!down && held_) {
                held_ = false;
                report("P RELEASE");
            }
        }
        if (down && stableButton_ && buttonPending_ && now - pressedAt_ >= QueryHoldMs) {
            buttonPending_ = false;
            held_ = true;
            report("P QUERY");
        }
    }
    void readHost(uint32_t now) {
        for (unsigned i = 0; i < 128 && Serial.available(); ++i) {
            int b = Serial.read();
            if (b == '\r') continue;
            if (b == '\n') {
                if (!overflow_ && inputSize_) {
                    input_[inputSize_] = '\0';
                    command(now);
                }
                inputSize_ = 0;
                overflow_ = false;
            } else if (inputSize_ < sizeof(input_) - 1 && b >= 32 && b <= 126) {
                input_[inputSize_++] = static_cast<char>(b);
            } else {
                overflow_ = true;
            }
        }
    }
    static bool validPhrase(const char* hex) {
        size_t length = strlen(hex);
        if (!length || length > MaxHex || length % 4) return false;
        for (auto p = hex; *p; ++p)
            if (!(*p >= '0' && *p <= '9') && !(*p >= 'A' && *p <= 'F')) return false;
        return true;
    }
    void command(uint32_t now) {
        if (!strcmp(input_, "P CAPS")) {
            report("P CAPS SEQ HOLD");
            return;
        }
        // Legacy commands have no suffix. Only accept nonzero eight-digit hex IDs.
        uint32_t id = 0;
        char* suffix = strstr(input_, " #");
        if (suffix) {
            if (strlen(suffix) != 10) return;
            for (const char* p = suffix + 2; *p; ++p) {
                if (*p >= '0' && *p <= '9') id = (id << 4) | (*p - '0');
                else if (*p >= 'A' && *p <= 'F') id = (id << 4) | (*p - 'A' + 10);
                else return;
            }
            if (!id) return;
            *suffix = '\0';
        }
        if (!strcmp(input_, "P PING")) {
            linked_ = true;
            lastHost_ = now;
            report(modem_.ready() ? "P READY" : "P WAIT");
        } else if (!linked_) {
            return;
        } else if (!strcmp(input_, "P RING")) {
            if (!ring_ || ringId_ != id) {
                ringId_ = id;
                ring_ = true;
                ringAt_ = nextRing_ = now;
            }
        } else if (!strcmp(input_, "P STOP")) {
            stop(id);
        } else if (!strncmp(input_, "P SAY ", 6) && validPhrase(input_ + 6)) {
            ring_ = false;
            if (phrase_[0] && phraseId_) report("P CANCELLED", phraseId_);
            phraseId_ = id;
            memcpy(phrase_, input_ + 6, strlen(input_ + 6) + 1);
        } else if (id) {
            report("P ERROR COMMAND", id);
        }
    }
    void handleModem(const ModemEvent& event, uint32_t now) {
        if (event.kind == ModemEventKind::CommandResult && event.command == ModemCommand::Initialize) {
            char message[28];
            snprintf(message, sizeof(message), "P ERROR INIT %d", event.value);
            report(message);
        } else if (event.kind == ModemEventKind::TtsEnded) {
            report(event.ok ? "P SPOKEN" : "P ERROR AUDIO", speechId_);
        } else if (event.kind == ModemEventKind::Unresponsive ||
                   event.kind == ModemEventKind::ProtocolFault) {
            stop();
            toneActive_ = true;
            report("P ERROR MODEM");
        } else if (event.kind == ModemEventKind::CommandResult && event.command == ModemCommand::RingTone) {
            toneActive_ = toneStarting_ ? event.ok : !event.ok;
            if (toneStarting_ && event.ok) report("P RINGING", toneId_);
            if (!toneStarting_ && event.ok) {
                // QLTONE returns OK before freeing the audio path for QTTS.
                releasingTone_ = true;
                toneReleasedAt_ = now + ToneReleaseMs;
            }
            if (!event.ok) {
                if (toneStarting_ && toneId_ == ringId_) ring_ = false;
                report("P ERROR TONE", toneId_);
            }
        } else if (event.kind == ModemEventKind::CommandResult && event.command == ModemCommand::PlayTts) {
            report(event.ok ? "P SPEAKING" : "P ERROR AUDIO", speechId_);
        }
    }
    void dispatch(uint32_t now) {
        if (modem_.busy()) return;
        if (releasingTone_ && !due(now, toneReleasedAt_)) return;
        releasingTone_ = false;
        if ((!ring_ || stopQueued_ || phrase_[0]) && toneActive_) {
            if (due(now, stopRetry_)) {
                toneStarting_ = false;
                toneId_ = stopQueued_ ? stopId_ : ringId_;
                if (modem_.ringTone(false, now)) stopRetry_ = now + 500;
            }
            return;
        }
        if (stopQueued_) {
            if (modem_.localAudioInProgress()) {
                if (due(now, stopRetry_) && modem_.stopTts(now)) stopRetry_ = now + 500;
                return;
            }
            stopQueued_ = false;
            report("P STOPPED", stopId_);
        }
        if (phrase_[0] && !modem_.localAudioInProgress() && modem_.playTts(phrase_, now)) {
            speechId_ = phraseId_;
            phrase_[0] = '\0';
            return;
        }
        if (ring_ && !modem_.localAudioInProgress() && due(now, nextRing_) && modem_.ringTone(true, now)) {
            toneStarting_ = true;
            toneId_ = ringId_;
            nextRing_ = now + RingRepeatMs;
        }
    }
};
Phone phone;
}

void setup() { phone.begin(); }
void loop() { phone.step(); }
#endif
