# Lucide icon attribution

The Spacewar status bar uses two Lucide Icons glyphs:
- [keyboard.svg](https://github.com/lucide-icons/lucide/blob/main/icons/keyboard.svg)
  (source commit `254582887503f763af4e284f05bc858464ff664d)).
- [lock-keyhole.svg](https://github.com/lucide-icons/lucide/blob/main/icons/lock-keyhole.svg)
  (source commit `97fcbd189d5f5d855d26bb1698680367cf3d9391)).

The strokes are expanded to filled paths, because GNOME Shell recolours
symbolic icons only by their fill. The licence comment is inside the `<svg>`
element: the image loader looks only at the first bytes. The shapes are unchanged.

Lucide is distributed under the ISC License. The two imported glyphs are
derived from Feather and also carry the MIT notice. The complete notices are
installed in `/usr/share/doc/spacewar-touch/Licenses/Lucide-ISC`.
