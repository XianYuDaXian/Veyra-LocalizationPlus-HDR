#!/usr/bin/env python3
"""HDR and SDR use the same caption priority before filtering paint by channel."""
from itertools import product
from pathlib import Path

from test_radio_lyrics import QGuiApplication, QQmlApplicationEngine, QObject, QUrl, descendants, settle, song


ROOT = Path(__file__).resolve().parents[2]
MUSIC, RADIO, NPC, POLICE = (1, 2, 4, 8)


def caption(source):
    return dict(visible=True, source=source, original=f'{source} greeting', translation=f'{source} greeting', audioId=source)


def main():
    app = QGuiApplication([])
    engine = QQmlApplicationEngine()
    engine.loadData(b'''import QtQuick
        Window { width:1280; height:720; visible:true
            Hud { objectName:"hud"; anchors.fill:parent }
        }''', QUrl.fromLocalFile(str(ROOT / 'qml/Veyra/overlay/TestHdrRouting.qml')))
    window, = engine.rootObjects()
    hud = window.findChild(QObject, 'hud')
    assert hud.property('supportsHdrRouting') is True, 'HUD does not accept separate paint masks'
    cases = [
        (dict(music=song()), MUSIC),
        (dict(caption=caption('radio')), RADIO),
        (dict(caption=caption('podcast')), RADIO),
        (dict(caption=caption('npc')), NPC),
        (dict(caption=caption('police')), POLICE),
        (dict(caption=caption('npc'), music=song()), MUSIC),
        (dict(caption=dict(channels=[caption('radio'), caption('npc')])), RADIO),
        (dict(caption=dict(channels=[caption('police'), caption('radio')])), POLICE | RADIO),
        (dict(caption=caption('radio'), music=song(), musicPosition='bottom'), RADIO),
        (dict(caption=caption('radio'), music=song(), musicPosition='right'), RADIO | MUSIC),
    ]
    for (data, expected), mask in product(cases, (0, MUSIC, RADIO, NPC, POLICE, 15)):
        hud.setProperty('hudState', dict(active=True, reducedMotion=True, paintMask=mask, **data))
        settle(22)
        assert hud.property('paintedChannels') == expected & mask, (data, mask, hud.property('paintedChannels'))
    hud.setProperty('hudState', dict(caption=caption('radio'), active=True, reducedMotion=True))
    settle()
    assert hud.property('hasContent')

    # The native offscreen renderer can render immediately after setting HUD state.
    hud.setProperty('hudState', dict(active=True, reducedMotion=True, paintMask=MUSIC, music=song()))
    prepare = getattr(hud, 'prepareHdrFrame', None)
    assert callable(prepare), 'HDR must prepare the lyric delegates before synchronous rendering'
    prepare()
    line = next((item for item in descendants(hud) if item.objectName() == 'currentVerticalLyric'), None)
    assert line is not None and line.property('text') == song()['cues'][1]['translation'], ('the first HDR lyric frame must have current text without an event-loop delay')
    print('60 HDR/SDR routing cases, default paint mask and immediate lyric preparation verified')


if __name__ == '__main__':
    main()
