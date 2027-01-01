/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Exercise the actual SoftISP shaders and EGL import on trixie llvmpipe.
 * Its software renderer accepts mmap-able memfds without a camera or GPU.
 * A deliberately incomplete framebuffer simulates a failed render target.
 */
#include <algorithm>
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
#include "../src/libcamera/software_isp/debayer_egl.h"

#define CHECK(x) do { if (!(x)) { std::cerr << __LINE__ << ": " #x "\n"; std::exit(1); } } while (0)

namespace libcamera {

class DebayerEGLTest
{
	/* Sharp and slightly defocused white strokes on black, a neutral
	 * plateau, and genuinely coloured yellow and magenta patches. */
	static void strokes(DebayerEGL &gpu, FrameBuffer &input, FrameBuffer &output,
			    int fd, unsigned int phase, bool packed, bool soft,
			    double intensity, unsigned int frame)
	{
		DebayerParams params;
		params.analogueGain = 8.0f;
		params.blackLevel = RGB<double>(16.0 / 255.0);
		params.gains = { { 1.8, 1.0, 1.6 } };
		params.gamma = 1.0f / 2.2f;
		params.contrastExp = 1.08f;
		params.combinedMatrix = { { 1.55f, -0.48f, -0.07f,
					   -0.20f, 1.35f, -0.15f,
					   0.02f, -0.70f, 1.68f } };
		std::array<uint8_t, 256 * 64> pixels{};
		for (int y = 0; y < 64; ++y) {
			auto row = &pixels[256 * y];
			for (int x = 0; x < 64; ++x) {
				/* The 32-pixel preview samples the centres at 6 and 17
				 * in both the 56-column and 60-column input crops. */
				const int distance = std::abs(x % 11 - 6);
				/* Hold ambient black constant as the stroke brightens. */
				const double blur[] = { 1.0, 0.84, 0.15 };
				const double stroke = soft ? (distance < 3 ? intensity * blur[distance] : 0.003)
							   : (distance <= 1 ? intensity : 0.0);
				RGB<double> light(x < 22 ? stroke : (x >= 25 && x < 36 ? intensity : 0.0));
				if (x >= 39 && x < 50)
					light = { { 0.55, 0.46, 0.10 } };
				if (x >= 53)
					light = { { 0.50, 0.14, 0.45 } };
				unsigned int site = ((y % 2) * 2 + x % 2) ^ phase;
				unsigned int channel = site == 0 ? 0 : site == 3 ? 2 : 1;
				double signal = light[channel] / params.gains[channel];
				unsigned int value = std::min(1023L, 64L + std::lround(956.0 * signal));
				if (packed) {
					row[x / 4 * 5 + x % 4] = value >> 2;
					row[x / 4 * 5 + 4] |= (value & 3) << (2 * (x % 4));
				} else {
					row[x * 2] = value & 255;
					row[x * 2 + 1] = value >> 8;
				}
			}
		}

		CHECK(pwrite(fd, pixels.data(), pixels.size(), 0) == static_cast<ssize_t>(pixels.size()));
		gpu.process(frame, &input, &output, params);
		CHECK(output.metadata().status == FrameMetadata::FrameSuccess);
		std::array<uint8_t, 4 * 32 * 32> rgb{};
		glReadPixels(0, 0, 32, 32, GL_RGBA, GL_UNSIGNED_BYTE, rgb.data());
		CHECK(glGetError() == GL_NO_ERROR);
		for (int y = 2; y < 30; ++y) {
			auto row = &rgb[y * 32 * 4];
			int darkest = 255, lightest = 0, tint = 0;
			for (int x = 0; x < 11; ++x) {
				auto p = row + x * 4;
				tint = std::max(tint, std::abs(2 * p[1] - p[0] - p[2]));
				darkest = std::min(darkest, int(p[1]));
				lightest = std::max(lightest, int(p[1]));
			}
			if (y == 2 || tint >= 14 || darkest >= 27 || lightest <= 205) {
				std::cerr << "RAW10 " << (packed ? "CSI2" : "unpacked")
					  << " phase " << phase << " soft " << soft << " level " << intensity
					  << " row " << y << " G " << darkest << ".." << lightest
					  << " tint " << tint;
				for (int x : { 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 22, 29 }) {
					auto p = row + x * 4;
					std::cerr << " " << int(p[0]) << "/" << int(p[1]) << "/" << int(p[2]);
				}
				std::cerr << std::endl;
			}
			CHECK(tint < 14);
			CHECK(darkest < 27 && lightest > 205);
			auto white = row + 15 * 4;
			CHECK(white[1] > 215 && std::abs(white[0] - white[1]) < 4 &&
			      std::abs(white[2] - white[1]) < 4);
			auto yellow = row + 22 * 4;
			CHECK(yellow[0] > yellow[2] + 85 && yellow[1] > yellow[2] + 85);
			auto magenta = row + 29 * 4;
			CHECK(magenta[0] > magenta[1] + 85 && magenta[2] > magenta[1] + 85);
		}
		if (intensity == 3.0 && !soft) {
			/* The plateau clipped all channels. Extreme warm-light
			 * gains must not turn it magenta or cyan. */
			for (double red : { 0.83, 1.01 }) {
				params.gains = { { red, 1.0, 3.3 } };
				frame += 3;
				gpu.process(frame, &input, &output, params);
				CHECK(output.metadata().status == FrameMetadata::FrameSuccess);
				glReadPixels(0, 0, 32, 32, GL_RGBA, GL_UNSIGNED_BYTE, rgb.data());
				CHECK(glGetError() == GL_NO_ERROR);
				auto white = &rgb[(15 * 32 + 15) * 4];
				CHECK(white[1] > 230 && std::abs(white[0] - white[1]) < 4 &&
				      std::abs(white[2] - white[1]) < 4);
			}
		}
	}

public:
	static void run()
	{
		CameraManager cm;
		auto display = eGL::probeDisplay();
		CHECK(display != EGL_NO_DISPLAY);
		SharedFD src{ memfd_create("raw10", MFD_CLOEXEC) };
		SharedFD dst{ memfd_create("rgba", MFD_CLOEXEC) };
		constexpr unsigned int bytes = 256 * 64;
		CHECK(src.isValid() && ftruncate(src.get(), bytes) == 0);
		CHECK(dst.isValid() && ftruncate(dst.get(), bytes) == 0);
		CHECK(!DebayerEGL::probe(cm, display, -1));
		CHECK(DebayerEGL::probe(cm, display, dst.get()));
		FrameBuffer input(std::array{ FrameBuffer::Plane{ src, 0, bytes } });
		FrameBuffer output(std::array{ FrameBuffer::Plane{ dst, 0, bytes } });
		auto &meta = input._d()->metadata();
		meta.status = FrameMetadata::FrameSuccess;
		meta.sequence = 42;
		meta.timestamp = 12345678;
		DebayerEGL gpu(std::make_unique<SwStatsCpu>(cm), cm, display);
		const auto *stats = static_cast<const SwIspStats *>(mmap(
			nullptr, sizeof(SwIspStats), PROT_READ, MAP_SHARED, gpu.getStatsFD().get(), 0));
		CHECK(stats != MAP_FAILED);
		int inputs = 0, outputs = 0, events = 0;
		gpu.inputBufferReady.connect(&inputs, [&](FrameBuffer *b) { CHECK(b == &input); inputs++; });
		gpu.outputBufferReady.connect(&outputs, [&](FrameBuffer *b) { CHECK(b == &output); outputs++; });
		gpu.stats_->statsReady.connect(&events, [&](uint32_t frame, uint32_t id) {
			CHECK(id == 0 && frame == 3u * events);
			events++;
		});
		const PixelFormat raw[] = { formats::SRGGB10, formats::SGRBG10, formats::SGBRG10, formats::SBGGR10 };
		const PixelFormat csi[] = { formats::SRGGB10_CSI2P, formats::SGRBG10_CSI2P,
					    formats::SGBRG10_CSI2P, formats::SBGGR10_CSI2P };
		for (bool wide : { false, true }) {
			for (bool packed : { false, true }) {
				for (unsigned int phase = 0; phase < 4; ++phase) {
					std::array<uint8_t, bytes> pixels{};
					for (unsigned int y = 0; y < 64; ++y) {
						uint8_t *row = &pixels[256 * y];
						for (unsigned int x = 0; x < 64; ++x) {
							unsigned int index = ((y % 2) * 2 + x % 2) ^ phase;
							unsigned int value = index == 0 ? 180 : index == 3 ? 46 : 108;
							if (wide && (y < 12 || y >= 52))
								value = 42; /* outside the centred 2:1 crop */
							if (packed) {
								row[(x / 4) * 5 + x % 4] = value;
							} else {
								row[x * 2] = (value << 2) & 255;
								row[x * 2 + 1] = value >> 6;
							}
						}
					}
					CHECK(pwrite(src.get(), pixels.data(), bytes, 0) == bytes);
					StreamConfiguration in, out;
					in.size = Size(64, 64);
					in.pixelFormat = packed ? csi[phase] : raw[phase];
					in.stride = 256;
					out.size = Size(32, wide ? 16 : 32);
					out.pixelFormat = formats::XRGB8888;
					out.stride = 256;
					for (bool lsc : { false, true }) {
						std::cout << in.pixelFormat << " -> " << out.size << " LSC " << lsc << std::endl;
						CHECK(gpu.configure(in, { std::cref(out) }, true, lsc) == 0);
						CHECK(std::abs(2 * gpu.inputCrop_.y + int(gpu.inputCrop_.height) - 64) <= 4);
						CHECK(gpu.start() == 0);
						DebayerParams params;
						for (unsigned int cell = 0; cell < 17 * 17; ++cell)
							params.lscLut[cell * 4] = 64 - (cell % 17) * 2;
						/* A cached texture with no storage cannot be attached. */
						gpu.eglImageOutCache_.emplace_back(dst,
							std::make_unique<eGLImage>(GL_RGBA, 32, out.size.height, 256, GL_TEXTURE1, 1));
						gpu.process(3 * events, &input, &output, params);
						CHECK(!stats->valid && output.metadata().status == FrameMetadata::FrameError);
						CHECK(output.metadata().planes()[0].bytesused == 0);
						CHECK(gpu.eglImageOutCache_.empty());
						gpu.process(3 * events, &input, &output, params);
						CHECK(output.metadata().status == FrameMetadata::FrameSuccess);
						CHECK(output.metadata().sequence == 42 && output.metadata().timestamp == 12345678);
						CHECK(stats->valid && stats->numPixels_ > 0);
						CHECK(stats->sum_.r() == 180 * stats->numPixels_);
						CHECK(stats->sum_.g() == 108 * stats->numPixels_);
						CHECK(stats->sum_.b() == 46 * stats->numPixels_);
						std::array<uint8_t, 4 * 32 * 32> rgb{};
						glReadPixels(0, 0, 32, out.size.height, GL_RGBA, GL_UNSIGNED_BYTE, rgb.data());
						CHECK(glGetError() == GL_NO_ERROR);
						for (unsigned int y = 4; y < out.size.height - 4; y++) {
							for (int x = 4; x < 28; x++) {
								auto p = &rgb[(y * 32 + x) * 4];
								if (!lsc)
									CHECK(std::abs(p[0] - 180) <= 1);
								CHECK(std::abs(p[1] - 108) <= 1);
								CHECK(std::abs(p[2] - 46) <= 1 && p[3] == 255);
							}
						}
						if (lsc)
							CHECK(rgb[(8 * 32 + 6) * 4] - rgb[(8 * 32 + 26) * 4] > 35);
						if (!wide && !phase && lsc) {
							for (unsigned int cell = 0; cell < 17 * 17; ++cell)
								params.lscLut[cell * 4] = 64;
							params.lscLutVersion++;
							/* Read noise beside a sharp colour edge, including the low RAW10 bits. */
							uint32_t noise = 17;
							pixels.fill(0);
							for (unsigned int y = 0; y < 64; ++y) {
								auto row = &pixels[256 * y];
								for (unsigned int x = 0; x < 64; ++x) {
									noise = 1664525u * noise + 1013904223u;
									unsigned int value = 56 + (noise >> 28);
									if (x >= 32)
										value = y % 2 ? (x % 2 ? 272 : 448)
											      : (x % 2 ? 448 : 656);
									if (packed) {
										auto offset = x / 4 * 5;
										row[offset + x % 4] = value >> 2;
										row[offset + 4] |= (value & 3) << (2 * (x % 4));
									} else {
										row[x * 2] = value & 255;
										row[x * 2 + 1] = value >> 8;
									}
								}
							}
							CHECK(pwrite(src.get(), pixels.data(), bytes, 0) == bytes);
							params.analogueGain = 16.0f;
							params.blackLevel = RGB<double>(16.0 / 255.0);
							params.gains = { { 1.6, 1.0, 1.4 } };
							params.gamma = 1.0f / 2.2f;
							gpu.process(3 * events, &input, &output, params);
							CHECK(output.metadata().status == FrameMetadata::FrameSuccess);
							glReadPixels(0, 0, 32, 32, GL_RGBA, GL_UNSIGNED_BYTE, rgb.data());
							CHECK(glGetError() == GL_NO_ERROR);
							int n = 0, chroma = 0, green = 0;
							for (int y = 2; y < 30; ++y) {
								for (int x = 2; x < 15; ++x) {
									auto p = &rgb[(y * 32 + x) * 4];
									chroma += std::abs(2 * p[1] - p[0] - p[2]);
									green += p[1];
									++n;
								}
								auto edge = &rgb[(y * 32 + 17) * 4];
								CHECK(edge[0] > edge[1] + 45 && edge[1] > edge[2] + 10);
							}
							CHECK(chroma < 5 * n && green < 18 * n);
							std::cout << "RAW10 dark chroma " << double(chroma) / n
								  << " green " << double(green) / n << std::endl;
						}
						if (!wide && !lsc) {
							for (bool soft : { false, true }) {
								for (double intensity : { 0.76, 1.30, 1.90, 3.00 })
									strokes(gpu, input, output, src.get(), phase,
										packed, soft, intensity, 3 * events);
							}
							CHECK(pwrite(src.get(), pixels.data(), bytes, 0) == bytes);
						}
						gpu.stop();
					}
				}
			}
		}
		CHECK(inputs == 146 && outputs == 146 && events == 146);
		munmap(const_cast<SwIspStats *>(stats), sizeof(SwIspStats));
	}
};

} /* namespace libcamera */

int main()
{
	libcamera::DebayerEGLTest::run();
	return 0;
}
