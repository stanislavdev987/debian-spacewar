/* SPDX-License-Identifier: MIT */
/* Run PipeWire's real PropInfo enumeration without a sensor or a daemon. */
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <set>
#include <span>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <spa/buffer/buffer.h>
#include <spa/utils/list.h>
#include <spa/utils/ringbuffer.h>
#include <libcamera/base/shared_fd.h>

#include <spa/node/node.h>
#include <spa/param/param.h>
#include <spa/pod/filter.h>
#include <spa/pod/vararg.h>
#include <libcamera/control_ids.h>
#include <libcamera/controls.h>

using namespace libcamera;

struct Fixture {
	const ControlInfoMap &controls() const { return info; }
	ControlInfoMap info;
};

struct impl { Fixture *camera; };
#include "camera-buffer.inc"
struct port {
	struct buffer buffers[1]{};
	uint32_t n_buffers = 1;
	struct spa_ringbuffer ring = SPA_RINGBUFFER_INIT();
};
static void spa_libcamera_buffer_recycle(impl *, port *, uint32_t) { assert(false); }
static void freeBuffers(impl *, port *) {}
#undef spa_log_debug
#define spa_log_debug(...) ((void)0)
#include "camera-clear.inc"

static void testBufferRelease()
{
	/* A pair of planes sharing one libcamera-owned descriptor. */
	SharedFD owner(open("/dev/null", O_RDONLY | O_CLOEXEC));
	assert(owner.isValid());
	spa_data planes[2]{};
	for (auto &plane : planes) {
		plane.type = SPA_DATA_DmaBuf;
		plane.fd = owner.get();
	}
	spa_buffer output{};
	output.n_datas = 2;
	output.datas = planes;
	port stream;
	stream.buffers[0].outbuf = &output;
	stream.buffers[0].flags = BUFFER_FLAG_ALLOCATED;
	assert(spa_libcamera_clear_buffers(nullptr, &stream) == 0);
	assert(stream.n_buffers == 0);
	assert(fcntl(owner.get(), F_GETFD) >= 0);
	for (const auto &plane : planes)
		assert(plane.type == SPA_ID_INVALID && plane.fd == -1);
	std::puts("SPACEWAR_SPA_BUFFERS_OK borrowed plane descriptors");
}

static std::set<uint32_t> ids;
static uint32_t nextIndex;

static void collect(const spa_result_node_params &result)
{
	const auto *property = spa_pod_find_prop(result.param, nullptr, SPA_PROP_INFO_id);
	uint32_t id = 0;
	assert(property && spa_pod_get_id(&property->value, &id) == 0);
	assert(ids.insert(id).second);
	assert(result.next > result.index);
	nextIndex = result.next;
}

/* Replace the event transport, not the plugin's enumeration or POD builder. */
#define spa_node_emit_result(hooks, seq, res, type, result) collect(*(result))
#include "camera-controls.inc"

int main()
{
	testBufferRelease();
	float gains[] = { 0.1f, 0.1f };
	const ControlValue pair{std::span<const float, 2>{gains}};
	Fixture fake{ControlInfoMap({
		{ &controls::Brightness, ControlInfo(-1.0f, 1.0f, 0.0f) },
		{ &controls::ExposureTime, ControlInfo(1, 20000, 50) },
		{ &controls::AwbEnable, ControlInfo(false, true, true) },
		{ &controls::ColourGains, ControlInfo(pair, pair, pair) },
		{ &controls::ColourCorrectionMatrix, ControlInfo(-1.0f, 1.0f, pair) },
	}, controls::controls)};
	assert(fake.info.size() == 5);
	impl source{&fake};
	const std::set<uint32_t> expected = {
		SPA_PROP_brightness, SPA_PROP_exposure, SPA_PROP_START_CUSTOM + controls::AwbEnable.id()
	};
	auto enumerate = [&](uint32_t start, uint32_t count) {
		assert(spa_libcamera_enum_controls(&source, nullptr, 0, start, count, nullptr) == 0);
	};
	enumerate(0, 100);
	assert(ids == expected);
	ids.clear();
	nextIndex = 0;
	for (size_t i = 0; i < expected.size(); ++i)
		enumerate(nextIndex, 1);
	enumerate(nextIndex, 1);
	enumerate(UINT32_MAX, 1);
	assert(ids == expected);
	assert(!spa_libcamera_scalar_control(&controls::Brightness, ControlInfo(pair, pair)));
	assert(!spa_libcamera_scalar_control(&controls::Brightness, ControlInfo(-1.0f, 1.0f, pair)));
	assert(!spa_libcamera_scalar_control(&controls::Brightness, ControlInfo(-1.0f, 1)));
	std::puts("SPACEWAR_SPA_CONTROLS_OK scalar, vector, mixed defaults and paging");
}
