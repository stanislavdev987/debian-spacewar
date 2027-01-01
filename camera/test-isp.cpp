/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Exercise the compiled IPA with synthetic statistics and V4L2 controls. */
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <dlfcn.h>
#include <iostream>
#include <memory>
#include <string>
#include <sys/mman.h>
#include <unistd.h>
#include <vector>

#include <linux/v4l2-controls.h>
#include <libcamera/ipa/ipa_interface.h>
#include <libcamera/ipa/softisp_ipa_interface.h>
#include "libcamera/internal/camera_sensor_properties.h"
#include "libcamera/internal/software_isp/debayer_params.h"
#include "libcamera/internal/software_isp/swisp_stats.h"
#include "camera_sensor_helper.h"

using namespace libcamera;
using namespace libcamera::ipa;
using namespace libcamera::ipa::softisp;

#define CHECK(x) do { if (!(x)) { std::cerr << __LINE__ << ": " #x "\n"; std::exit(1); } } while (0)

template<typename T>
struct Buffer {
	SharedFD fd{ memfd_create("ipa-test", MFD_CLOEXEC) };
	T *data;
	Buffer()
	{
		CHECK(fd.isValid() && ftruncate(fd.get(), sizeof(T)) == 0);
		data = static_cast<T *>(mmap(nullptr, sizeof(T), PROT_READ | PROT_WRITE,
					     MAP_SHARED, fd.get(), 0));
		CHECK(data != MAP_FAILED);
		*data = T{};
	}
	~Buffer() { munmap(data, sizeof(T)); }
};

struct Sensor {
	const char *model;
	int min, max, margin;
	bool legacy;
	double gain(int code) const
	{
		if (min)
			return double(code) / min;
		double unity = max == 978 ? 1024 : 16384;
		return unity / (unity - code);
	}
};

enum class Profile { Full, Eeprom, Neutral };

static void test(decltype(&ipaCreate) create, const Sensor &s, int peak, Profile profile = Profile::Full)
{
	std::cout << s.model << " gain " << s.min << ".." << s.max << " peak " << peak << std::endl;
	auto helper = CameraSensorHelperFactoryBase::create(s.legacy ? "s5kjn1-legacy" : s.model);
	CHECK(helper && helper->exposureMargin() == unsigned(s.margin));
	for (int c = s.min; c <= s.max; ++c) {
		CHECK(std::abs(helper->gain(c) - s.gain(c)) < 1e-8);
		CHECK(std::abs(int(helper->gainCode(s.gain(c))) - c) <= 1);
	}
	const auto *props = CameraSensorProperties::get(s.model);
	CHECK(props && props->sensorDelays.exposureDelay == 2 && props->sensorDelays.gainDelay == 2);
	const auto in = ControlId::Direction::In;
	Control<int32_t> exp(V4L2_CID_EXPOSURE, "Exposure", "v4l2", in);
	Control<int32_t> gain(V4L2_CID_ANALOGUE_GAIN, "Gain", "v4l2", in);
	Control<int32_t> blank(V4L2_CID_VBLANK, "VBlank", "v4l2", in);
	Control<int32_t> focus(V4L2_CID_FOCUS_ABSOLUTE, "Focus", "v4l2", in);
	const ControlIdMap ids{ { exp.id(), &exp }, { gain.id(), &gain }, { blank.id(), &blank } };
	const ControlIdMap lensIds{ { focus.id(), &focus } };
	ControlInfoMap sensor{
		{ { &exp, ControlInfo(8, 3200 - s.margin, 200) },
		  { &gain, ControlInfo(s.min, s.max, s.min) },
		  { &blank, ControlInfo(128, 32000, 128) } }, ids
	};
	ControlInfoMap lens;
	if (std::string(s.model) != "imx471")
		lens = ControlInfoMap{ { { &focus, ControlInfo(0, s.min ? 1023 : 4095, 0) } }, lensIds };
	IPACameraSensorInfo info{};
	info.model = s.model;
	info.bitsPerPixel = 10;
	info.outputSize = Size(4096, 3072);
	info.activeArea = info.analogCrop = info.pixelArrayArea = Rectangle(info.outputSize);
	info.minLineLength = info.maxLineLength = 5000;
	info.pixelRate = 480000000;
	info.minFrameLength = 3200;
	info.maxFrameLength = 35072;

	Buffer<SwIspStats> stats;
	Buffer<DebayerParams> params;
	std::unique_ptr<IPASoftIspInterface> ipa(static_cast<IPASoftIspInterface *>(create()));
	ControlInfoMap camera;
	bool ccm = false, lsc = false;
	const char *suffix = profile == Profile::Full ? "" : profile == Profile::Eeprom ? "-eeprom" : "-neutral";
	std::string file = std::string("/tmp/fixture/") + s.model + suffix + ".yaml";
	CHECK(ipa->init(IPASettings{ file, s.model }, stats.fd, params.fd, info, sensor,
			lens, &camera, &ccm, &lsc) == 0);
	CHECK(ccm == (profile == Profile::Full));
	CHECK(lsc == (profile != Profile::Neutral));
	IPAConfigInfo config{};
	config.sensorInfo = info;
	config.sensorControls = sensor;
	config.lensControls = lens;
	config.scalerCrop = info.activeArea;
	if (profile == Profile::Full && std::string(s.model) == "imx471") {
		/* Only the old 19.2 MHz A063 driver needs the clock correction. */
		auto checkTiming = [&](uint32_t minimum, uint32_t maximum, uint64_t rate, int64_t frameUs) {
			auto mode = config;
			auto &front = mode.sensorInfo;
			front.outputSize = Size(2304, 1728);
			front.activeArea = front.analogCrop = front.pixelArrayArea = Rectangle(front.outputSize);
			front.minLineLength = minimum;
			front.maxLineLength = maximum;
			front.pixelRate = rate;
			front.minFrameLength = 1782;
			front.maxFrameLength = 2602;
			mode.scalerCrop = front.activeArea;
			CHECK(ipa->configure(mode, &camera) == 0);
			const auto duration = camera.at(&controls::FrameDurationLimits).min().get<int64_t>();
			CHECK(std::abs(duration - frameUs) <= 1);
		};
		checkTiming(2304, 2304 + 65535, 137000000, 41623);
		checkTiming(2560, 2560, 109600000, 41623);
		checkTiming(2560, 2560, 137000000, 33299);
	}
	CHECK(ipa->configure(config, &camera) == 0);
	CHECK((camera.find(&controls::AfMode) != camera.end()) == (peak >= 0));
	CHECK(ipa->start() == 0);
	int position = 120, moves = 0, last = 0;
	struct Settings { int lines; int code; };
	Settings settings[2] = { { 200, s.min }, { 200, s.min } };
	unsigned int events = 0;
	ipa->setSensorControls.connect(&events, [&](const ControlList &values, const ControlList &vcm) {
		settings[events % 2] = { values.get(exp.id()).get<int32_t>(), values.get(gain.id()).get<int32_t>() };
		CHECK(settings[events % 2].code >= s.min && settings[events % 2].code <= s.max);
		events++;
		if (peak < 0) {
			CHECK(vcm.empty());
			return;
		}
		int target = vcm.get(focus.id()).get<int32_t>();
		CHECK(target >= 120 && target <= 820);
		if (position != target) {
			moves++;
			last = position;
			position = target;
		}
	});
	std::vector<double> tail;
	int settled = -1;
	/* A continuous session also has to refocus and survive a flat scene. */
	const std::vector<int> scenes = peak == 470 ? std::vector<int>{ 470, 135, 805, 0, 470 }
						 : std::vector<int>{ peak };
	int heldPosition = position;
	const bool queueAhead = profile == Profile::Full && std::string(s.model) == "imx471";
	for (unsigned int frame = 0; frame < scenes.size() * 420; ++frame) {
		const int target = scenes[frame / 420];
		auto applied = settings[frame % 2];
		ControlList v4l2(sensor);
		v4l2.set(exp.id(), applied.lines);
		v4l2.set(gain.id(), applied.code);
		if (frame != 1 || !queueAhead) {
			ipa->queueRequest(frame, ControlList(camera));
			ipa->computeParams(frame);
		}
		auto &p = *params.data;
		CHECK(std::isfinite(p.gains.r()) && std::isfinite(p.gains.b()));
		CHECK(p.gains.r() > 0 && p.gains.b() > 0);
		CHECK(std::abs(p.blackLevel.g() - 16.0 / 255) < 0.0001);
		if (frame == 10) {
			if (lsc)
				CHECK(p.lscLut[0] == 112 && p.lscLut[144 * 4] == 64);
			CHECK(p.gains.r() < 3 && p.gains.b() < 3);
		}
		double ev = applied.lines * s.gain(applied.code);
		if (frame >= 360)
			tail.push_back(ev);
		auto &st = *stats.data;
		st.valid = frame % 3 == 0;
		st.numPixels_ = 1000;
		st.sum_ = frame < 12 ? RGB<uint64_t>{ { 15000, 17000, 15000 } }
				     : RGB<uint64_t>{ { 96000, 96000, 96000 } };
		st.yHistogram.fill(0);
		st.yHistogram[std::clamp(4 + int(ev / 20), 4, 63)] = 1000;
		double d = (position - target) / 85.0;
		double score = (target == 0 ? 0.02 : 1.0 / (1 + d * d)) * (1 + 0.005 * std::sin(frame));
		st.focus.fill({ uint64_t(100000 * score), 10000, 100 });
		if (frame == 0 && queueAhead) {
			ipa->queueRequest(1, ControlList(camera));
			ipa->computeParams(1);
		}
		ipa->processStats(frame, 0, v4l2);
		CHECK(events == frame + 1);
		if (frame < 2 && queueAhead) {
			CHECK(settings[frame].lines == applied.lines);
			CHECK(settings[frame].code == applied.code);
		}
		if (frame % 420 == 270)
			settled = moves;
		if (frame % 420 == 419) {
			CHECK(moves == settled);
			if (target > 0) {
				CHECK(std::abs(position - target) <= 16);
				CHECK(last < position);
				heldPosition = position;
			} else if (!target) {
				CHECK(position == heldPosition);
			}
		}
	}
	if (profile == Profile::Full && peak == 470 && s.min == 32) {
		/* A darker field needs a shutter between two 10 ms cycles.
		 * This fixture has exactly 960 sensor lines per lamp cycle. */
		for (unsigned int i = 0; i < 111; ++i) {
			auto frame = events;
			auto applied = settings[frame % 2];
			ControlList v4l2(sensor);
			v4l2.set(exp.id(), applied.lines);
			v4l2.set(gain.id(), applied.code);
			ControlList request(camera);
			if (i >= 105) {
				request.set(controls::ExposureTimeMode, controls::ExposureTimeModeManual);
				request.set(controls::AnalogueGainMode, controls::AnalogueGainModeManual);
				request.set(controls::ExposureTime, 12345);
				request.set(controls::AnalogueGain, 2.0f);
			}
			ipa->queueRequest(frame, request);
			ipa->computeParams(frame);
			auto &st = *stats.data;
			st.valid = frame % 3 == 0;
			st.yHistogram.fill(0);
			double ev = applied.lines * s.gain(applied.code);
			st.yHistogram[std::clamp(4 + int(ev / 310), 4, 63)] = 1000;
			ipa->processStats(frame, 0, v4l2);
			CHECK(events == frame + 1);
			auto chosen = settings[frame % 2];
			if (i >= 80 && i < 105) {
				CHECK(chosen.lines >= 959 && std::abs(std::remainder(chosen.lines, 960.0)) < 1.1);
				CHECK(chosen.lines * s.gain(chosen.code) > 2000);
			}
			if (i > 105) {
				CHECK(std::abs(chosen.lines - 1185) <= 1);
				CHECK(chosen.code == 64);
			}
		}
	}
	if (profile == Profile::Full && std::string(s.model) == "imx471") {
		/* Alternate illuminants and scene brightness. Replay 0..5 frames
		 * of extra control latency on top of the current sensor frame. */
		std::vector<Settings> history(6, settings[(events - 1) % 2]);
		auto previous = *params.data;
		double maxStep = 0.0, maxColour = 0.0, maxCcm = 0.0;
		for (unsigned int delay = 0; delay <= 5; ++delay) {
			double low = 1e9, high = 0;
			for (unsigned int i = 0; i < 288; ++i) {
				auto frame = events;
				const auto applied = history[history.size() - 1 - delay];
				ControlList v4l2(sensor);
				v4l2.set(exp.id(), applied.lines);
				v4l2.set(gain.id(), applied.code);
				ipa->queueRequest(frame, ControlList(camera));
				ipa->computeParams(frame);
				const auto &p = *params.data;
				const auto &a = previous.gains;
				CHECK(p.gains.r() > 0 && p.gains.b() > 0);
				maxColour = std::max({ maxColour, std::abs(p.gains.r() / a.r() - 1.0),
						       std::abs(p.gains.b() / a.b() - 1.0) });
				for (size_t j = 0; j < 9; ++j) {
					const double d = p.combinedMatrix.data()[j] - previous.combinedMatrix.data()[j];
					CHECK(std::isfinite(d));
					maxCcm = std::max(maxCcm, std::abs(d));
				}
				previous = p;
				auto &st = *stats.data;
				st.valid = frame % 3 == 0;
				st.yHistogram.fill(0);
				const double appliedEv = applied.lines * s.gain(applied.code);
				int bin = std::clamp(4 + int(appliedEv / (i < 108 ? 170 : 14)), 4, 63);
				if (i < 24)
					bin = i % 6 < 3 ? 4 : 63;
				st.yHistogram[bin] = 1000;
				st.sum_ = (i / 66) % 2 ? RGB<uint64_t>{ { 50000, 96000, 115000 } }
							: RGB<uint64_t>{ { 115000, 96000, 50000 } };
				ipa->processStats(frame, 0, v4l2);
				CHECK(events == frame + 1);
				const auto chosen = settings[frame % 2];
				const auto prev = history.back();
				const double ev = chosen.lines * s.gain(chosen.code);
				const double step = std::abs(std::log2(ev / (prev.lines * s.gain(prev.code))));
				CHECK(std::isfinite(step));
				maxStep = std::max(maxStep, step);
				if (i > 240) {
					low = std::min(low, ev);
					high = std::max(high, ev);
				}
				history.push_back(chosen);
			}
			CHECK(low > 220 && high < 350 && high <= low * 1.1);
		}
		std::cout << "max step EV=" << maxStep << " WB=" << maxColour << " CCM=" << maxCcm << std::endl;
		CHECK(maxStep > 0.04 && maxStep < 0.13);
		CHECK(maxColour > 0.005 && maxColour < 0.0241);
		CHECK(maxCcm > 0 && maxCcm < 0.015);
	}
	ipa->stop();
	const auto [low, high] = std::minmax_element(tail.begin(), tail.end());
	std::cout << "EV " << *low << ".." << *high << ", focus " << position << std::endl;
	const bool front = std::string(s.model) == "imx471";
	CHECK(*low > (front ? 300 : 130) && *high < (front ? 480 : 220) && *high < *low * 1.08);
}

int main()
{
	void *mod = dlopen("src/ipa/softisp/ipa_softisp.so", RTLD_NOW);
	if (!mod)
		std::cerr << dlerror() << std::endl;
	CHECK(mod);
	auto create = reinterpret_cast<decltype(&ipaCreate)>(dlsym(mod, "ipaCreate"));
	CHECK(create);
	for (int peak : { 135, 470, 805, 0 }) {
		test(create, { "imx766", 0, 16128, 48, false }, peak);
		test(create, { "s5kjn1", 32, 2048, 44, false }, peak);
	}
	test(create, { "s5kjn1", 1, 64, 44, true }, 470);
	test(create, { "imx471", 0, 978, 22, false }, -1);
	/* Fresh APT install, both before importing tuning and without EEPROM.
	 * An actuator must stay idle when its individual limits are unavailable. */
	for (auto profile : { Profile::Eeprom, Profile::Neutral }) {
		int peak = profile == Profile::Eeprom ? 470 : -1;
		test(create, { "imx766", 0, 16128, 48, false }, peak, profile);
		test(create, { "s5kjn1", 32, 2048, 44, false }, peak, profile);
		test(create, { "imx471", 0, 978, 22, false }, -1, profile);
	}
	return 0;
}
