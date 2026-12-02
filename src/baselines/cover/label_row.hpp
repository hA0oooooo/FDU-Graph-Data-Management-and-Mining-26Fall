#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>

struct Label {
    std::vector<uint8_t> bytes;
    int last = 0;

    void append_number(unsigned value) {
        while (value >= 128) {
            bytes.push_back(static_cast<uint8_t>((value & 127) | 128));
            value >>= 7;
        }
        bytes.push_back(static_cast<uint8_t>(value));
    }

    void append(int rank, int distance) {
        append_number(rank - last);
        append_number(distance);
        last = rank;
    }
};

struct Cursor {
    const std::vector<uint8_t>& bytes;
    size_t position = 0;
    int rank = 0, distance = 0;
    explicit Cursor(const Label& label) : bytes(label.bytes) {}

    unsigned read_number() {
        unsigned value = 0;
        for (int shift = 0;; shift += 7) {
            unsigned byte = bytes[position++];
            value |= (byte & 127) << shift;
            if (byte < 128) return value;
        }
    }

    bool next() {
        if (position == bytes.size()) return false;
        rank += read_number();
        distance = read_number();
        return true;
    }
};
