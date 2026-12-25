"""Speaker IDs in the BanG Dream! 1.7B GGUF, grouped for the speech picker."""

ASSET = 'qwen3-tts-bangdream'
MODEL = 'qwen3-tts-1.7b-bangdream'
DEFAULT_VOICE = 'mygo_anon'

# The GGUF assigns separate IDs to the four alternate performances.
VOICES = {
    'mygo_anon': ('Chihaya Anon', '千早爱音'),
    'mygo_tomori': ('Takamatsu Tomori', '高松灯'),
    'mygo_raana': ('Kaname Raana', '要乐奈'),
    'mygo_soyo': ('Nagasaki Soyo', '长崎素世'),
    'mygo_soyo_tsuki': ('Nagasaki Soyo (Tsukinomori)', '长崎素世（月之森）'),
    'mygo_taki': ('Shiina Taki', '椎名立希'),
    'mujica_uika': ('Misumi Uika', '三角初华'),
    'mujica_mutsumi': ('Wakaba Mutsumi', '若叶睦'),
    'mujica_mortis': ('Mortis', '墨缇丝（Mortis）'),
    'mujica_umiri': ('Yahata Umiri', '八幡海铃'),
    'mujica_nyamu': ('Yutenji Nyamu', '祐天寺若麦'),
    'mujica_sakiko': ('Togawa Sakiko', '丰川祥子'),
    'mujica_sakiko_tsuki': ('Togawa Sakiko (Tsukinomori)', '丰川祥子（月之森）'),
    'ppp_kasumi': ('Toyama Kasumi', '户山香澄'),
    'ppp_tae': ('Hanazono Tae', '花园多惠'),
    'ppp_rimi': ('Ushigome Rimi', '牛込里美'),
    'ppp_saaya': ('Yamabuki Saaya', '山吹沙绫'),
    'ppp_arisa': ('Ichigaya Arisa', '市谷有咲'),
    'ag_ran': ('Mitake Ran', '美竹兰'),
    'ag_moca': ('Aoba Moca', '青叶摩卡'),
    'ag_himari': ('Uehara Himari', '上原绯玛丽'),
    'ag_tomoe': ('Udagawa Tomoe', '宇田川巴'),
    'ag_tsugumi': ('Hazawa Tsugumi', '羽泽鸫'),
    'pp_aya': ('Maruyama Aya', '丸山彩'),
    'pp_hina': ('Hikawa Hina', '冰川日菜'),
    'pp_chisato': ('Shirasagi Chisato', '白鹭千圣'),
    'pp_maya': ('Yamato Maya', '大和麻弥'),
    'pp_eve': ('Wakamiya Eve', '若宫伊芙'),
    'ro_yukina': ('Minato Yukina', '凑友希那'),
    'ro_sayo': ('Hikawa Sayo', '冰川纱夜'),
    'ro_lisa': ('Imai Lisa', '今井莉莎'),
    'ro_ako': ('Udagawa Ako', '宇田川亚子'),
    'ro_ako_maou': ('Udagawa Ako (Demon Princess)', '宇田川亚子（大魔姬）'),
    'ro_rinko': ('Shirokane Rinko', '白金燐子'),
    'hhw_kokoro': ('Tsurumaki Kokoro', '弦卷心'),
    'hhw_kaoru': ('Seta Kaoru', '濑田薰'),
    'hhw_hagumi': ('Kitazawa Hagumi', '北泽育美'),
    'hhw_kanon': ('Matsubara Kanon', '松原花音'),
    'hhw_misaki': ('Okusawa Misaki', '奥泽美咲'),
    'mo_mashiro': ('Kurata Mashiro', '仓田真白'),
    'mo_touko': ('Kirigaya Touko', '桐谷透子'),
    'mo_nanami': ('Hiromachi Nanami', '广町七深'),
    'mo_tsukushi': ('Futaba Tsukushi', '二叶筑紫'),
    'mo_rui': ('Yashio Rui', '八潮瑠唯'),
    'ras_layer': ('LAYER', '和奏瑞依（LAYER）'),
    'ras_lock': ('LOCK', '朝日六花（LOCK）'),
    'ras_masking': ('MASKING', '佐藤益木（MASKING）'),
    'ras_pareo': ('PAREO', '鳰原令王那（PAREO）'),
    'ras_chuchu': ('CHU²', '珠手知由（CHU²）'),
}


def voice_id(value):
    if not value:
        return DEFAULT_VOICE
    for key, names in VOICES.items():
        if value == key or value in names:
            return key
    raise ValueError('请选择已部署的 BanG Dream! 音色')


def synthesis_parameters(parameters, version, platform, config):
    result = {**parameters, 'voice': voice_id(parameters.get('voice'))}
    # The 0.2.0 MLX talker returns noise without an error for this Q4_K_M model.
    # Keep explicit backend choices and leave other versions to the provider.
    if version == '0.2.0' and platform == 'macos-arm64':
        backend = parameters.get('backend') or config.get('backend') or 'auto'
        if str(backend).strip().lower() == 'auto':
            result['backend'] = 'cpu'
    return result
