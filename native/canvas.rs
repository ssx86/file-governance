//! Double-buffered native Win32 drawing in device-independent coordinates.
use governance::wide;
use std::collections::HashMap;
use windows_sys::Win32::{Foundation::*, Graphics::Gdi::*};
pub const INK: u32 = 0x152f38;
pub const MUTED: u32 = 0x536971;
pub const TEAL: u32 = 0x006b61;
pub const AQUA: u32 = 0x41e0ba;
pub const LINE: u32 = 0xdce5e7;
pub const BG: u32 = 0xf3f6f7;
pub const WHITE: u32 = 0xffffff;
pub const MINT: u32 = 0xe3f6f1;
pub const RED: u32 = 0xc33731;
pub const AMBER: u32 = 0xa4550b;
pub const DARK: u32 = 0x10343b;
pub const PALE: u32 = 0xf5faf9;
pub fn color(c: u32) -> u32 {
    (c & 255) << 16 | (c & 65280) | c >> 16
}
pub struct Canvas {
    pub dc: HDC,
    pub w: i32,
    pub h: i32,
    fonts: HashMap<(i32, i32), HFONT>,
}
pub fn bounds(x: i32, y: i32, w: i32, h: i32) -> RECT {
    RECT {
        left: x,
        top: y,
        right: x + w,
        bottom: y + h,
    }
}
impl Canvas {
    pub fn new(dc: HDC, w: i32, h: i32, scale: f64) -> Self {
        unsafe {
            SetBkMode(dc, TRANSPARENT as _);
            SetMapMode(dc, MM_ANISOTROPIC);
            SetWindowExtEx(dc, 1000, 1000, std::ptr::null_mut());
            SetViewportExtEx(
                dc,
                (scale * 1000.).round() as _,
                (scale * 1000.).round() as _,
                std::ptr::null_mut(),
            );
        }
        Self {
            dc,
            w,
            h,
            fonts: HashMap::new(),
        }
    }
    pub fn rect(&self, x: i32, y: i32, w: i32, h: i32, c: u32) {
        if w <= 0 || h <= 0 {
            return;
        }
        unsafe {
            let b = CreateSolidBrush(color(c));
            FillRect(self.dc, &bounds(x, y, w, h), b);
            DeleteObject(b);
        }
    }
    pub fn round(&self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32) {
        if w <= 0 || h <= 0 {
            return;
        }
        unsafe {
            let b = CreateSolidBrush(color(c));
            let old = SelectObject(self.dc, b);
            let p = SelectObject(self.dc, GetStockObject(NULL_PEN));
            RoundRect(self.dc, x, y, x + w + 1, y + h + 1, r * 2, r * 2);
            SelectObject(self.dc, p);
            SelectObject(self.dc, old);
            DeleteObject(b);
        }
    }
    pub fn panel(&self, x: i32, y: i32, w: i32, h: i32) {
        self.round(x, y, w, h, 12, LINE);
        self.round(x + 1, y + 1, w - 2, h - 2, 11, WHITE)
    }
    pub fn text(
        &mut self,
        s: &str,
        x: i32,
        y: i32,
        w: i32,
        h: i32,
        size: i32,
        weight: i32,
        fg: u32,
        right: bool,
    ) {
        if w <= 0 {
            return;
        }
        unsafe {
            let f = *self.fonts.entry((size, weight)).or_insert_with(|| {
                CreateFontW(
                    -size,
                    0,
                    0,
                    0,
                    weight,
                    0,
                    0,
                    0,
                    DEFAULT_CHARSET as _,
                    0,
                    0,
                    CLEARTYPE_QUALITY as _,
                    0,
                    wide("Microsoft YaHei UI").as_ptr(),
                )
            });
            let old = SelectObject(self.dc, f);
            SetTextColor(self.dc, color(fg));
            let mut r = bounds(x, y, w, h);
            DrawTextW(
                self.dc,
                wide(s).as_ptr(),
                -1,
                &mut r,
                DT_SINGLELINE
                    | DT_VCENTER
                    | DT_END_ELLIPSIS
                    | DT_NOPREFIX
                    | if right { DT_RIGHT } else { 0 },
            );
            SelectObject(self.dc, old);
        }
    }
    pub fn label(&mut self, s: &str, x: i32, y: i32, w: i32, c: u32) {
        self.text(s, x, y, w, 24, 14, 400, c, false)
    }
    pub fn title(&mut self, s: &str, x: i32, y: i32, w: i32) {
        self.text(s, x, y, w, 28, 17, 700, INK, false)
    }
    pub fn folder(&self, x: i32, y: i32) {
        self.round(x, y, 9, 6, 2, 0xd38924);
        self.round(x, y + 3, 20, 13, 2, 0xe69e32);
        self.round(x, y + 5, 20, 11, 2, 0xf6bf59)
    }
    pub fn disk(&self, x: i32, y: i32, c: u32) {
        for i in 0..2 {
            self.round(x, y + 9 * i, 22, 7, 2, c);
            self.rect(x + 15, y + 2 + 9 * i, 4, 2, WHITE)
        }
    }
}
impl Drop for Canvas {
    fn drop(&mut self) {
        for f in self.fonts.values() {
            unsafe {
                DeleteObject(*f);
            }
        }
    }
}
