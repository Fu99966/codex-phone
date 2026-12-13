"""Map a transcribed request to the same commands on the bench and SIP handset."""
import re

VOICE_ACTIONS = {
    "进度": "status", "当前进度": "status", "查进度": "status", "进度怎么样": "status",
    "查看当前进度": "status", "查询进度": "status",
    "重播": "repeat", "请重播": "repeat", "再说一遍": "repeat", "再播一遍": "repeat",
    "结束": "hangup", "结束通话": "hangup", "挂断": "hangup", "挂机": "hangup",
}
VOICE_CHARACTERS = str.maketrans("進當麼樣請說結話掛斷機詢", "进当么样请说结话挂断机询")


def voice_action(text):
    phrase = re.sub(r"[\s。！？、，,.!?]", "", text.translate(VOICE_CHARACTERS))
    return VOICE_ACTIONS.get(phrase)
