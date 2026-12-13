import AudioToolbox
import AVFoundation
import Foundation

@main
struct Microphone {
    static func main() async {
        let dictation = CommandLine.arguments.count == 3 && CommandLine.arguments[2] == "--until-stop"
        guard CommandLine.arguments.count == 2 || dictation else {
            fputs("Usage: microphone output.wav [--until-stop]\n", stderr)
            exit(2)
        }
        var allowed = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
        if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
            allowed = await AVCaptureDevice.requestAccess(for: .audio)
        }
        guard allowed else {
            fputs("麦克风权限未开启。\n", stderr)
            exit(1)
        }

        do {
            let url = URL(fileURLWithPath: CommandLine.arguments[1])
            let settings: [String: Any] = [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVSampleRateKey: 16000,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsFloatKey: false,
            ]
            let recorder = try AVAudioRecorder(url: url, settings: settings)
            guard recorder.prepareToRecord() else { exit(1) }
            AudioServicesPlaySystemSound(1057)
            try await Task.sleep(nanoseconds: 350_000_000)
            if dictation {
                guard recorder.record(forDuration: 60) else { exit(1) }
                let input = FileHandle.standardInput
                let command = await Task.detached { input.readDataToEndOfFile() }.value
                guard command == Data("submit".utf8) && recorder.isRecording else {
                    recorder.stop()
                    exit(1)
                }
            } else {
                guard recorder.record(forDuration: 4) else { exit(1) }
                try await Task.sleep(nanoseconds: 4_150_000_000)
            }
            recorder.stop()
        } catch {
            fputs("录音失败：\(error.localizedDescription)\n", stderr)
            exit(1)
        }
    }
}
