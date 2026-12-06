// SPDX-License-Identifier: GPL-3.0-only
#include "ui/RecordingHudRenderer.h"
#include "veyra/engine/RecordingHud.h"

#include <QFile>
#include <QGuiApplication>
#include <QQuickWindow>
#include <QTemporaryDir>
#include <cstdio>

int main(int argc, char** argv) {
    QGuiApplication app(argc, argv);
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
    QTemporaryDir dir;
    if (!dir.isValid()) return 1;
    QFile hud(dir.filePath("Hud.qml"));
    constexpr auto fixture=R"(
import QtQuick
Item {
    property int hudApiVersion: 1
    property var hudState: ({})
    property bool hasContent: true
    property bool supportsHdrRouting: true
    function prepareHdrFrame() {}
    Rectangle { x: parent.width - 8; y: 8; width: 4; height: 4; color: "white" }
}
)";
    if (!hud.open(QIODevice::WriteOnly) || hud.write(fixture)!=qint64(qstrlen(fixture))) return 1;
    hud.close();
    using veyra::engine::RecordingHud;
    const auto mailbox=std::make_shared<RecordingHud>();
    veyra::ui::RecordingHudRenderer renderer(mailbox,QUrl::fromLocalFile(hud.fileName()),true);
    renderer.setState({{QStringLiteral("active"),true}});
    const auto check=[&](int logicalWidth,int logicalHeight,qreal ratio,int pixelWidth,int pixelHeight,
                         int left,int top,int side) {
        const auto extent=RecordingHud::pack(pixelWidth,pixelHeight);
        mailbox->extent.store(extent);
        renderer.tick(QSize(logicalWidth,logicalHeight),ratio);
        const auto frame=mailbox->snapshot();
        if (!frame || frame->extent!=extent || frame->rgba.size()!=size_t(pixelWidth)*pixelHeight*4) {
            std::fputs("HDR HUD did not publish the physical viewport\n",stderr);
            return false;
        }
        for (int y=0;y<pixelHeight;++y) for (int x=0;x<pixelWidth;++x) {
            const bool inside=x>=left && x<left+side && y>=top && y<top+side;
            if (frame->rgba[(size_t(y)*pixelWidth+x)*4+3]!=(inside ? 255 : 0)) {
                std::fprintf(stderr,"HUD coverage differs at %d,%d for %dx%d @ %.2f\n",x,y,logicalWidth,logicalHeight,ratio);
                return false;
            }
        }
        return true;
    };
    if (!check(140,70,1,140,70,132,8,4) || !check(80,40,1.75,140,70,126,14,7)
        || !check(84,44,1.75,147,77,133,14,7)) return 1;
    return 0;
}
