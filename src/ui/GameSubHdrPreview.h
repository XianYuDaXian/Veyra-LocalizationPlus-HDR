// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QUrl>
#include <QVariantMap>
#include <functional>
#include <memory>

class QWindow;

namespace veyra::ui {
class GameSubHdrPreview final {
public:
    explicit GameSubHdrPreview(std::function<void(int)> presentedMaskChanged);
    ~GameSubHdrPreview();
    void setState(QWindow* overlay, QUrl source, const QVariantMap& scene,
                  const QVariantMap& settings);

private:
    struct Impl;
    std::unique_ptr<Impl> d_;
};
} // namespace veyra::ui
