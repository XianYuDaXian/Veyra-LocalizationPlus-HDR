#!/usr/bin/env python3
"""HDR and SDR use the same caption priority before filtering paint by channel."""
from itertools import product
from math import isclose
from pathlib import Path

from test_radio_lyrics import QGuiApplication, QQmlApplicationEngine, QObject, QUrl, descendants, settle, song


from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QImage
from PySide6.QtQml import QQmlComponent
from PySide6.QtQuick import QQuickRenderControl, QQuickRenderTarget, QQuickWindow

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
        hud.setProperty('previewPaintMask', mask)
        hud.setProperty('hudState', dict(active=True, reducedMotion=True, **data))
        settle(22)
        assert hud.property('paintedChannels') == expected & mask, (data, mask, hud.property('paintedChannels'))
    hud.setProperty('previewPaintMask', 15)
    hud.setProperty('hudState', dict(caption=caption('radio'), active=True, reducedMotion=True))
    settle()
    assert hud.property('hasContent')

    state = dict(active=True, caption=dict(channels=[caption('radio'), caption('police')]), music=song())
    state['offsets'] = {'radio': {'x': 5, 'y': 10}, 'npc': {'x': -7, 'y': 0},
                        'music': {'x': 0, 'y': 3}, 'police': {'x': 0, 'y': -5}}
    hud.setProperty('hudState', state)
    settle()
    layer = hud.findChild(QObject, 'videoOverlayLayer')
    assert isclose(layer.property('dialogOffset').x(), hud.width() * .05)
    assert isclose(layer.property('musicOffset').y(), hud.height() * .03)
    assert isclose(layer.property('policeOffset').y(), -hud.height() * .05)
    state.update(caption=caption('npc'), music=None)
    hud.setProperty('hudState', state)
    settle()
    assert isclose(layer.property('dialogOffset').x(), -hud.width() * .07)
    state['offsets']['npc'] = {'x': -80, 'y': 200}
    hud.setProperty('hudState', state)
    settle()
    assert isclose(layer.property('dialogOffset').x(), -hud.width() * .30)
    assert isclose(layer.property('dialogOffset').y(), hud.height() * .30)
    hud.setProperty('hudState', dict(active=True, reducedMotion=True, music=song()))
    hud.prepareHdrFrame()
    current = next((item for item in descendants(hud) if item.objectName() == 'currentVerticalLyric'), None)
    assert current is not None and current.property('text') == song()['cues'][1]['translation']
    verify_native_pixel_masks(engine)
    print('GameSub HDR routing, overlap priority, XY offsets, and immediate lyrics verified')


def verify_native_pixel_masks(engine):
    control = QQuickRenderControl()
    window = QQuickWindow(control)
    window.setColor(Qt.transparent)
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / 'qml/Veyra/overlay/Hud.qml')))
    hud = component.create()
    assert hud is not None, component.errorString()
    hud.setParentItem(window.contentItem())
    hud.setSize(QSize(800, 450))
    window.setGeometry(QRect(0, 0, 800, 450))
    image = QImage(1400, 788, QImage.Format_RGBA8888_Premultiplied)
    image.setDevicePixelRatio(1.75)
    image.fill(Qt.transparent)
    target = QQuickRenderTarget.fromPaintDevice(image)
    target.setDevicePixelRatio(1.75)
    window.setRenderTarget(target)
    hud.setProperty('hudState', dict(active=True, reducedMotion=True, pixelRatio=1.75,
                                    caption=dict(channels=[caption('radio'), caption('police')])))
    settle()  # Keep the upstream police caption reveal timing.

    def pixels(mask):
        hud.setProperty('previewPaintMask', mask)
        control.polishItems()
        control.sync()
        control.render()
        return bytes(image.constBits())

    try:
        combined, radio, police, empty = (pixels(m) for m in (15, RADIO, POLICE, 0))
        assert len({combined, radio, police, empty}) == 4
        assert not any(empty[3::4])
        assert pixels(15) == combined
    finally:
        window.setRenderTarget(QQuickRenderTarget())
        control.invalidate()


if __name__ == '__main__':
    main()
