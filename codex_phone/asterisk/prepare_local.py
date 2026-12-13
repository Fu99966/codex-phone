"""Create the private Asterisk instance used by the analog desk phone."""
import argparse
from ipaddress import IPv4Address
import math
from pathlib import Path
import secrets
import struct
import wave

PHONE_MODULES = (
    "res_sorcery_config", "res_sorcery_memory", "res_sorcery_astdb", "res_pjproject",
    "res_pjsip", "res_pjsip_session", "res_pjsip_pubsub", "res_pjsip_registrar",
    "res_pjsip_authenticator_digest", "res_pjsip_outbound_authenticator_digest",
    "res_pjsip_endpoint_identifier_user", "res_pjsip_sdp_rtp", "res_pjsip_caller_id",
    "res_rtp_asterisk", "res_timing_pthread", "chan_pjsip", "codec_ulaw", "format_wav", "format_pcm",
    "pbx_config", "app_stasis", "res_stasis", "res_stasis_answer", "res_stasis_recording",
    "res_stasis_snoop", "res_stasis_playback", "res_http_websocket", "res_websocket_client",
    "res_ari", "res_ari_model", "res_ari_asterisk", "res_ari_events", "res_ari_channels",
    "res_ari_playbacks", "res_ari_recordings", "res_ari_applications", "res_ari_endpoints",
    "res_clioriginate", "app_echo",
)


def prepare(prefix, directory, sip_host, sip_port, ari_port):
    templates = Path(__file__).resolve().parent
    executable = prefix / "sbin/asterisk"
    modules = prefix / "lib/asterisk/modules"
    if not executable.is_file() or not modules.is_dir():
        raise ValueError("Choose an Asterisk installation prefix containing sbin/asterisk and lib/asterisk/modules")
    if any(char in str(prefix) + str(directory) for char in "\n\r;"):
        raise ValueError("Asterisk paths cannot contain line breaks or semicolons")

    directory.mkdir(parents=True, mode=0o700)
    for folder in ("etc", "run", "sounds", "spool", "spool/recording", "logs"):
        (directory / folder).mkdir()
    documentation = prefix / "var/lib/asterisk/documentation"
    if documentation.is_dir():
        (directory / "documentation").symlink_to(documentation, target_is_directory=True)
    ari_password = secrets.token_hex(20)
    sip_password = secrets.token_hex(16)
    paths = {
        "astetcdir": directory / "etc",
        "astmoddir": modules,
        "astvarlibdir": directory,
        "astdatadir": directory,
        "astspooldir": directory / "spool",
        "astrundir": directory / "run",
        "astlogdir": directory / "logs",
    }
    (directory / "etc/asterisk.conf").write_text("[directories]\n" + "".join(
        f"{key} => {value}\n" for key, value in paths.items()
    ))
    (directory / "etc/modules.conf").write_text("[modules]\nautoload=no\n" + "".join(
        f"require={module}.so\n" for module in PHONE_MODULES
    ))
    (directory / "etc/rtp.conf").write_text("[general]\nrtpstart=19000\nrtpend=19020\n")
    (directory / "etc/manager.conf").write_text("[general]\nenabled=no\n")
    (directory / "etc/extensions.conf").write_text((templates / "extensions.conf.example").read_text())
    http = (templates / "http.conf.example").read_text()
    (directory / "etc/http.conf").write_text(http.replace("bindport=8088", f"bindport={ari_port}"))
    ari = (templates / "ari.conf.example").read_text()
    ari_file = directory / "etc/ari.conf"
    ari_file.write_text(ari.replace("CHANGE_THIS_LOCALLY", ari_password))
    ari_file.chmod(0o600)
    sip = (templates / "pjsip.conf.example").read_text()
    sip_file = directory / "etc/pjsip.conf"
    sip_file.write_text(sip.replace("bind=0.0.0.0:5060", f"bind={sip_host}:{sip_port}")
                        .replace("direct_media=no", f"direct_media=no\nmedia_address={sip_host}\n"
                                 "bind_rtp_to_media_address=yes\ndtmf_mode=rfc4733\nallow_transfer=no")
                        .replace("CHANGE_THIS_LOCALLY", sip_password))
    sip_file.chmod(0o600)
    env_file = directory / "ari.env"
    env_file.write_text(f"export CODEX_PHONE_ARI_USER=codex-phone\nexport CODEX_PHONE_ARI_PASSWORD={ari_password}\n")
    env_file.chmod(0o600)
    pin_file = directory / "ata-password.txt"
    pin_file.write_text(sip_password + "\n")
    pin_file.chmod(0o600)

    with wave.open(str(directory / "sounds/beep.wav"), "wb") as tone:
        tone.setparams((1, 2, 8000, 0, "NONE", ""))
        tone.writeframes(b"".join(
            struct.pack("<h", int(6000 * math.sin(2 * math.pi * 900 * sample / 8000))) for sample in range(1600)
        ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--sip-host", type=IPv4Address, required=True)
    parser.add_argument("--sip-port", type=int, default=5060)
    parser.add_argument("--ari-port", type=int, default=8088)
    args = parser.parse_args()
    if args.sip_host.is_unspecified or args.sip_host.is_multicast:
        parser.error("--sip-host must be a specific local interface address")
    if not all(1024 <= port <= 65535 for port in (args.sip_port, args.ari_port)):
        parser.error("select SIP and ARI ports from 1024 through 65535")
    directory = args.directory.expanduser().resolve()
    try:
        prepare(args.prefix.expanduser().resolve(), directory, args.sip_host, args.sip_port, args.ari_port)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"SIP {args.sip_host}:{args.sip_port}, extension 601, password stored in {directory / 'ata-password.txt'}")
    print(f"ARI address http://127.0.0.1:{args.ari_port}/ari")


if __name__ == "__main__":
    main()
