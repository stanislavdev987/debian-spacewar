// The window flows into its icon in the dock like in macOS. The bottom edge is drawn to
// the icon first, then the window runs down the funnel. progress: 0 window, 1 icon.
//
// The picture is bent by the GPU, a pixel at a time. The effect belongs to a layer of the
// size of the monitor with a clone of the window, not to the window itself: a window that
// is not maximized would be cut off by its own edges on the way to the dock.
import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import St from 'gi://St';

const DECLARATIONS = `
uniform vec4 window;
uniform vec4 icon;
uniform float bend;
uniform float run;
uniform vec2 area;
float spacewar_smooth(float v) {
    float x = clamp(v, 0.0, 1.0);
    return x * x * (3.0 - 2.0 * x);
}`;
// Everything in shares of the layer. From a pixel of the screen back to one of the window.
const CODE = `
vec2 at = cogl_tex_coord_in[0].st * area;
float way = max(1.0, icon.y - window.y);
float length_ = mix(window.w, way, bend);
float top = window.y + run * way;
float end = min(mix(window.y + window.w, icon.y, bend), top + length_);
float narrow = spacewar_smooth((at.y - window.y) / way) * bend;
float left = mix(window.x, icon.x, narrow);
float width = mix(window.z, icon.z, narrow);
vec2 from = vec2(window.x + (at.x - left) / width * window.z,
    window.y + (at.y - top) / length_ * window.w);
float edge = clamp((at.x - left) + 0.5, 0.0, 1.0) * clamp((left + width - at.x) + 0.5, 0.0, 1.0);
edge *= step(top, at.y) * step(at.y, end);
cogl_color_out = texture2D(cogl_sampler0, from / area) * edge * cogl_color_in.a;`;

const smooth = v => {
    const x = Math.max(0, Math.min(1, v));
    return x * x * (3 - 2 * x);
};

const GenieEffect = GObject.registerClass(
class SpacewarGenieEffect extends Shell.GLSLEffect {
    _init(params) {
        this._at = {};
        super._init(params);
        for (const name of ['window', 'icon', 'bend', 'run', 'area'])
            this._at[name] = this.get_uniform_location(name);
    }

    vfunc_build_pipeline() {
        this.add_glsl_snippet(Cogl.SnippetHook.FRAGMENT, DECLARATIONS, CODE, true);
    }

    send(name, values) {
        this.set_uniform_float(this._at[name], values.length, values);
    }
});

// window, icon: {x, y, width, height} on the monitor. The layer goes above the windows and
// below the dock. The caller hides the window and destroys the layer at the end.
export const GenieLayer = GObject.registerClass(
class SpacewarGenieLayer extends St.Widget {
    _init(actor, monitor, window, icon) {
        super._init({x: monitor.x, y: monitor.y, width: monitor.width, height: monitor.height});
        this.add_child(new Clutter.Clone({source: actor, ...window}));
        this._effect = new GenieEffect();
        this.add_effect(this._effect);
        this._effect.send('area', [monitor.width, monitor.height]);
        this._effect.send('window', [window.x, window.y, window.width, window.height]);
        this._effect.send('icon', [icon.x, icon.y, icon.width, icon.height]);
        this.progress = 0;
    }

    get progress() {
        return this._progress;
    }

    set progress(value) {
        this._progress = value;
        this._effect.send('bend', [smooth(value / 0.45)]);
        this._effect.send('run', [smooth((value - 0.12) / 0.88)]);
        this._effect.queue_repaint();
    }
});
