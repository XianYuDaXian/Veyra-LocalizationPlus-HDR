// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <algorithm>
#include <array>
#include <cstddef>

namespace veyra::engine {

inline constexpr int kOverlayReferenceWhiteNits = 203;

struct GameSubHdrPlan {
    std::array<int, 3> masks;
    std::array<int, 3> whiteNits;
    int commonNits = kOverlayReferenceWhiteNits;
    bool customized = false;
    bool mixed = false;
};

// HUD bits: music, radio/podcast, NPC, police. Radio and NPC share a dialogue layer.
constexpr GameSubHdrPlan planGameSubHdr(int channels, int radio, int npc, int music, int police) {
    const auto level = [](int nits) { return nits > 0 ? std::clamp(nits, 100, 600) : kOverlayReferenceWhiteNits; };
    GameSubHdrPlan plan{{channels & 6, channels & 1, channels & 8},
                        {level(channels & 4 ? npc : radio), level(music), level(police)}};
    int common = 0;
    for (std::size_t i = 0; i < plan.masks.size(); ++i) if (plan.masks[i]) {
        const int nits = plan.whiteNits[i];
        plan.customized |= nits != kOverlayReferenceWhiteNits;
        plan.mixed |= common != 0 && common != nits;
        common = nits;
    }
    if (common) plan.commonNits = common;
    return plan;
}

} // namespace veyra::engine
