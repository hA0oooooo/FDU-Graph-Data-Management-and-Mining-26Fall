#pragma once
#include <cstdint>

namespace failure_reach {
// Diagnostics are accumulated across sources, never used for timed decisions.
struct ConstructStats {
    uint64_t scans=0, extra=0, primary=0, secondary=0;
};
}
