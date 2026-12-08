#!/usr/bin/env python3
"""Exercise the actual HDR settings rows using a temporary profile."""
from pathlib import Path
from tempfile import TemporaryDirectory
import re

from test_radio_lyrics import QGuiApplication, QObject, QUrl, settle
from PySide6.QtCore import QPointF, Qt
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[2] / 'qml'
CHANNELS = ('music', 'radio', 'npc', 'police')


def bind_settings():
    main = (ROOT / 'Veyra/Main.qml').read_text(encoding='utf-8')
    page = (ROOT / 'Veyra/SettingsPage.qml').read_text(encoding='utf-8')
    properties = '\n'.join(re.findall(r'^\s+property (?:bool|int) \w*[hH]dr(?:Nits|Enabled): .+$', main, re.M))
    assert len(re.findall(r'property (?:bool|int)', properties)) == 9
    controls = page[page.index('    component GameSubHdrSwitch:'):page.index('    component GameSubOffsetRow:')]
    master = page[page.index('                            label: qsTr("HDR 字幕总开关")'):page.index('                    VEyebrow { text: qsTr("电台与播客")')]
    master = 'VGroup { VRow {\n' + master[:master.rfind('                    }') + len('                    }')]
    rows = '\n'.join(f'GameSubHdrSwitch {{ store: settings; channel: "{channel}" }}\n'
                     f'GameSubHdrBrightness {{ store: settings; channel: "{channel}" }}' for channel in CHANNELS)
    return f'''import QtQuick
import QtCore
import QtQuick.Layouts
import Veyra
Window {{
    id: root
    visible: true; width: 1100; height: 800
    property var gameSubOffsets: settings
    Settings {{ id: settings; location: hdrTestLocation; {properties}\n }}
    {controls}
    ColumnLayout {{ width: parent.width; spacing: 8; {master}\n{rows} }}
}}'''


def main():
    app = QGuiApplication([])
    with TemporaryDirectory() as tmp:
        engine = QQmlEngine()
        engine.addImportPath(str(ROOT))
        engine.rootContext().setContextProperty('hdrTestLocation', QUrl.fromLocalFile(str(Path(tmp) / 'offsets.ini')))
        fixture = Path(tmp) / 'TestGameSubHdrSettings.qml'
        fixture.write_text(bind_settings(), encoding='utf-8')
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(fixture)))
        window = component.create()
        assert window is not None, component.errorString()
        settle()

        def item(prefix, channel=''):
            result = window.findChild(QObject, 'set-gamesub-hdr' + prefix + channel)
            assert result is not None
            return result

        def click(control, x=None):
            pos = control.mapToScene(QPointF(control.width()/2 if x is None else x, control.height()/2))
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=pos.toPoint())
            settle(40)

        assert not item('').property('checked')
        assert not item('-', 'music').isEnabled()
        click(item(''))
        assert item('').property('checked')
        for channel in ('music', 'police'):
            click(item('-', channel))
            assert item('-', channel).property('checked')
        assert not item('-', 'radio').property('checked')
        assert not item('-nits-', 'npc').isEnabled()
        police = item('-nits-', 'police')
        assert police.property('value') == 300
        click(police, float(police.property('trackWidth')) * .8)
        assert police.property('value') == 500
        assert item('-nits-', 'music').property('value') == 300
        settle(600)  # Qt Settings batches writes before flushing the INI file.
        assert (Path(tmp) / 'offsets.ini').exists()
        window.close()
        del window
        settle()
        window = component.create()
        assert window is not None, component.errorString()
        settle()
        assert item('').property('checked') and item('-', 'music').property('checked')
        assert item('-nits-', 'police').property('value') == 500
        click(item(''))
        assert not item('-nits-', 'police').isEnabled()
        assert item('-nits-', 'police').property('value') == 500
        window.close()
    print('HDR controls: default off, independent region selection and brightness, profile persistence verified')


if __name__ == '__main__':
    main()
