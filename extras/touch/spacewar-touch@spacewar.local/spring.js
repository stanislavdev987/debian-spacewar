// SPDX-License-Identifier: MIT
// Springs on the frames of the stage. Nothing runs while everything is at rest.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';
import {SPRING, springAtRest, springStep} from './logic.js';

export class Motion {
    constructor() {
        this._live = new Set();
        this._tickers = new Set();
        this._timeline = null;
    }

    // draw(x) shows the value. size: what one unit of x stands for on the screen.
    spring(x, draw, params = SPRING, size = 1) {
        return new Spring(this, x, draw, params, size);
    }

    // tick(seconds) on every frame until the returned function is called.
    every(tick) {
        this._tickers.add(tick);
        this._run();
        return () => this._tickers.delete(tick);
    }

    _run() {
        if (this._timeline)
            return;
        this._last = 0;
        this._timeline = new Clutter.Timeline({actor: global.stage, duration: 1000, repeat_count: -1});
        this._timeline.connect('new-frame', () => this._frame());
        this._timeline.start();
    }

    _frame() {
        const now = GLib.get_monotonic_time();
        const dt = this._last ? (now - this._last) / 1e6 : 1 / 60;
        this._last = now;
        for (const spring of [...this._live])
            spring.step(dt);
        for (const tick of [...this._tickers]) {
            try {
                tick(dt);
            } catch (e) {
                this._tickers.delete(tick);
                console.warn(`Spacewar Touch: a motion failed: ${e.message}\n${e.stack}`);
            }
        }
        if (!this._live.size && !this._tickers.size)
            this._stop();
    }

    _stop() {
        this._timeline?.stop();
        this._timeline = null;
    }

    destroy() {
        this._live.clear();
        this._tickers.clear();
        this._stop();
    }
}

class Spring {
    constructor(motion, x, draw, params, size) {
        this._motion = motion;
        this._draw = draw;
        this._params = params;
        this._size = size;
        this.x = this.target = x;
        this.v = 0;
        this._done = null;
    }

    get moving() {
        return this._motion._live.has(this);
    }

    // Moves to the target, from the given velocity or from the current one. done runs at
    // rest, at once when animations are off.
    to(target, velocity, done = null) {
        this.target = target;
        if (velocity !== undefined)
            this.v = velocity;
        this._done = done;
        if (!St.Settings.get().enable_animations) {
            this._end();
            return;
        }
        this._motion._live.add(this);
        this._motion._run();
    }

    // The finger holds the value.
    set(x) {
        this._motion._live.delete(this);
        this.x = this.target = x;
        this.v = 0;
        this._done = null;
        this._show();
    }

    step(dt) {
        [this.x, this.v] = springStep(this.x, this.v, this.target, dt, this._params);
        if (springAtRest(this.x, this.v, this.target, this._size))
            this._end();
        else if (!this._show())
            this._end();
    }

    // The end state is set whatever happens to a frame.
    _end() {
        this._motion._live.delete(this);
        this.x = this.target;
        this.v = 0;
        this._show();
        const done = this._done;
        this._done = null;
        done?.();
    }

    stop() {
        this._motion._live.delete(this);
        this._done = null;
    }

    _show() {
        try {
            this._draw(this.x);
            return true;
        } catch (e) {
            console.warn(`Spacewar Touch: a motion failed: ${e.message}\n${e.stack}`);
            return false;
        }
    }
}
