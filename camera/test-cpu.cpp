/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Test the CPU fallback with side markers outside a centre-only crop. */
#include <array>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <sys/mman.h>
#include <unistd.h>
#include <vector>

#include <libcamera/camera_manager.h>
#include <libcamera/formats.h>
#include "libcamera/internal/framebuffer.h"
#include "../src/libcamera/software_isp/debayer_cpu.h"

using namespace libcamera;

#define CHECK(x) do { if (!(x)) { std::cerr << __LINE__ << ": " #x "\n"; std::exit(1); } } while (0)

static void test(const CameraManager &cm, bool packed, unsigned int phase, Size size)
{
	const PixelFormat raw[] = { formats::SRGGB10, formats::SGRBG10, formats::SGBRG10, formats::SBGGR10 };
	const PixelFormat csi[] = { formats::SRGGB10_CSI2P, formats::SGRBG10_CSI2P,
				    formats::SGBRG10_CSI2P, formats::SBGGR10_CSI2P };
	StreamConfiguration in, out;
	in.size = Size(128, 96);
	in.stride = 272;
	in.pixelFormat = packed ? csi[phase] : raw[phase];
	out.size = size;
	out.pixelFormat = formats::XRGB8888;
	out.stride = size.width * 4;
	std::cout << in.pixelFormat << " -> " << size << std::endl;
	SharedFD src{ memfd_create("raw10", MFD_CLOEXEC) };
	SharedFD dst{ memfd_create("xrgb", MFD_CLOEXEC) };
	unsigned int bytes = in.stride * in.size.height;
	unsigned int outputBytes = out.stride * out.size.height;
	std::vector<uint8_t> pixels(bytes);
	for (unsigned int y = 0; y < in.size.height; ++y) {
		uint8_t *row = &pixels[in.stride * y];
		for (unsigned int x = 0; x < in.size.width; ++x) {
			unsigned int site = ((y % 2) * 2 + x % 2) ^ phase;
			unsigned int value = site == 0 ? (x < 28 ? 180 : 68) :
					     site == 3 ? (x >= 100 ? 174 : 50) : 108;
			if (packed) {
				row[(x / 4) * 5 + x % 4] = value;
			} else {
				row[x * 2] = (value << 2) & 255;
				row[x * 2 + 1] = value >> 6;
			}
		}
	}
	CHECK(src.isValid() && pwrite(src.get(), pixels.data(), bytes, 0) == bytes);
	CHECK(dst.isValid() && ftruncate(dst.get(), outputBytes) == 0);
	FrameBuffer input(std::array{ FrameBuffer::Plane{ src, 0, bytes } });
	FrameBuffer truncated(std::array{ FrameBuffer::Plane{ src, 0, bytes / 2 } });
	FrameBuffer output(std::array{ FrameBuffer::Plane{ dst, 0, outputBytes } });
	for (FrameBuffer *b : { &input, &truncated }) {
		b->_d()->metadata().status = FrameMetadata::FrameSuccess;
		b->_d()->metadata().sequence = 42;
		b->_d()->metadata().timestamp = 12345678;
	}
	int inputs = 0, outputs = 0, events = 0;
	auto stats = std::make_unique<SwStatsCpu>(cm);
	stats->statsReady.connect(&events, [&](uint32_t frame, uint32_t id) {
		CHECK(id == 0 && frame == events * 3u);
		events++;
	});
	DebayerCpu cpu(std::move(stats), cm);
	cpu.inputBufferReady.connect(&inputs, [&](FrameBuffer *) { inputs++; });
	cpu.outputBufferReady.connect(&outputs, [&](FrameBuffer *b) { CHECK(b == &output); outputs++; });
	auto bad = in;
	bad.stride = 64;
	CHECK(cpu.configure(bad, { std::cref(out) }, false, false) < 0);
	CHECK(cpu.configure(in, { std::cref(out) }, true, true) == 0);
	CHECK(cpu.inputCrop_ == (size.width == 48 ? Rectangle(0, 0, 128, 96) : Rectangle(0, 12, 128, 72)));
	CHECK(cpu.start() == 0);
	DebayerParams params;
	cpu.process(0, &truncated, &output, params);
	CHECK(output.metadata().status == FrameMetadata::FrameError);
	CHECK(output.metadata().planes()[0].bytesused == 0);
	std::vector<uint8_t> rgb(outputBytes);
	for (int i = 1; i <= 3; ++i) {
		/* Alternate identity, half-strength red, identity in one stream. */
		for (unsigned int cell = 0; cell < 17 * 17; ++cell)
			params.lscLut[cell * 4] = i == 2 ? 32 : 64;
		params.lscLutVersion++;
		cpu.process(i * 3, &input, &output, params);
		CHECK(output.metadata().status == FrameMetadata::FrameSuccess);
		CHECK(output.metadata().planes()[0].bytesused == outputBytes);
		CHECK(output.metadata().sequence == 42 && output.metadata().timestamp == 12345678);
		CHECK(pread(dst.get(), rgb.data(), outputBytes, 0) == outputBytes);
		for (unsigned int y = 0; y < size.height; ++y) {
			for (unsigned int x : { 4u, size.width / 2, size.width - 5 }) {
				const uint8_t *p = &rgb[y * out.stride + x * 4];
				int red = x == 4 ? 180 : 68;
				if (i == 2)
					red /= 2;
				CHECK(std::abs(p[0] - (x > size.width / 2 ? 174 : 50)) <= 2);
				CHECK(std::abs(p[1] - 108) <= 2);
				CHECK(std::abs(p[2] - red) <= 2 && p[3] == 255);
			}
		}
	}
	cpu.stop();
	CHECK(inputs == 4 && outputs == 4 && events == 4);
}

int main()
{
	CameraManager cm;
	for (unsigned int phase = 0; phase < 4; ++phase)
		for (bool packed : { false, true })
			for (Size size : { Size(48, 36), Size(64, 36) })
				test(cm, packed, phase, size);
	return 0;
}
