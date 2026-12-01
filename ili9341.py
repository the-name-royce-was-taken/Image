"""ILI9341 LCD/Touch module."""
from time import sleep
from math import cos, sin, pi, radians
from sys import implementation
from framebuf import FrameBuffer, RGB565  # type: ignore
from micropython import const  # type: ignore


def color565(r, g, b):
    """Return RGB565 color value.

    Args:
        r (int): Red value.
        g (int): Green value.
        b (int): Blue value.
    """
    return (r & 0xf8) << 8 | (g & 0xfc) << 3 | b >> 3


class Display(object):
    """Serial interface for 16-bit color (5-6-5 RGB) IL9341 display.

    Note: All coordinates are zero based.
    """

    # command constants from ili9341 datasheet
    NOP = const(0x00)
    SWRESET = const(0x01)
    RDDID = const(0x04)
    RDDST = const(0x09)
    SLPIN = const(0x10)
    SLPOUT = const(0x11)
    PTLON = const(0x12)
    NORON = const(0x13)
    RDMODE = const(0x0A)
    RDMADCTL = const(0x0B)
    RDPIXFMT = const(0x0C)
    RDIMGFMT = const(0x0D)
    RDSELFDIAG = const(0x0F)
    INVOFF = const(0x20)
    INVON = const(0x21)
    GAMMASET = const(0x26)
    DISPLAY_OFF = const(0x28)
    DISPLAY_ON = const(0x29)
    SET_COLUMN = const(0x2A)
    SET_PAGE = const(0x2B)
    WRITE_RAM = const(0x2C)
    READ_RAM = const(0x2E)
    PTLAR = const(0x30)
    VSCRDEF = const(0x33)
    MADCTL = const(0x36)
    VSCRSADD = const(0x37)
    PIXFMT = const(0x3A)
    WRITE_DISPLAY_BRIGHTNESS = const(0x51)
    READ_DISPLAY_BRIGHTNESS = const(0x52)
    WRITE_CTRL_DISPLAY = const(0x53)
    READ_CTRL_DISPLAY = const(0x54)
    WRITE_CABC = const(0x55)
    READ_CABC = const(0x56)
    WRITE_CABC_MINIMUM = const(0x5E)
    READ_CABC_MINIMUM = const(0x5F)
    FRMCTR1 = const(0xB1)
    FRMCTR2 = const(0xB2)
    FRMCTR3 = const(0xB3)
    INVCTR = const(0xB4)
    DFUNCTR = const(0xB6)
    PWCTR1 = const(0xC0)
    PWCTR2 = const(0xC1)
    PWCTRA = const(0xCB)
    PWCTRB = const(0xCF)
    VMCTR1 = const(0xC5)
    VMCTR2 = const(0xC7)
    RDID1 = const(0xDA)
    RDID2 = const(0xDB)
    RDID3 = const(0xDC)
    RDID4 = const(0xDD)
    GMCTRP1 = const(0xE0)
    GMCTRN1 = const(0xE1)
    DTCA = const(0xE8)
    DTCB = const(0xEA)
    POSC = const(0xED)
    ENABLE3G = const(0xF2)
    PUMPRC = const(0xF7)

    MIRROR_ROTATE = {
        (False, 0): 0x80,
        (False, 90): 0xE0,
        (False, 180): 0x40,
        (False, 270): 0x20,
        (True, 0): 0xC0,
        (True, 90): 0x60,
        (True, 180): 0x00,
        (True, 270): 0xA0
    }

    def __init__(self, spi, cs, dc, rst, width=240, height=320,
                 rotation=0, mirror=False, bgr=True, gamma=True,
                 x_offset=0, y_offset=0):
        """Initialize display.

        Args:
            spi: SPI interface.
            cs: Chip select pin.
            dc: Data/command pin.
            rst: Reset pin, or None when reset is hardwired to 3V3.
            width: Screen width.
            height: Screen height.
            rotation: 0, 90, 180 or 270.
            mirror: Mirror display.
            bgr: Swap red and blue.
            gamma: Enable custom gamma correction.
            x_offset: X-axis origin offset.
            y_offset: Y-axis origin offset.
        """
        self.spi = spi
        self.cs = cs
        self.dc = dc
        self.rst = rst
        self.width = width
        self.height = height

        if (mirror, rotation) not in self.MIRROR_ROTATE:
            raise ValueError('Rotation must be 0, 90, 180 or 270.')
        else:
            self.rotation = self.MIRROR_ROTATE[mirror, rotation]
            if bgr:
                self.rotation |= 0b00001000

        self.offset = bool(x_offset or y_offset)
        self.x_offset = x_offset
        self.y_offset = y_offset

        # initialize gpio pins and select implementation methods
        if implementation.name == 'circuitpython':
            self.cs.switch_to_output(value=True)
            self.dc.switch_to_output(value=False)

            if self.rst is None:
                self.reset = self.reset_noop
            else:
                self.rst.switch_to_output(value=True)
                self.reset = self.reset_cpy

            self.write_cmd = self.write_cmd_cpy
            self.write_data = self.write_data_cpy

        else:
            self.cs.init(self.cs.OUT, value=1)
            self.dc.init(self.dc.OUT, value=0)

            if self.rst is None:
                self.reset = self.reset_noop
            else:
                self.rst.init(self.rst.OUT, value=1)
                self.reset = self.reset_mpy

            self.write_cmd = self.write_cmd_mpy
            self.write_data = self.write_data_mpy

        # reset is skipped when rst is None
        self.reset()

        # send initialization commands
        self.write_cmd(self.SWRESET)
        sleep(.1)
        self.write_cmd(self.PWCTRB, 0x00, 0xC1, 0x30)
        self.write_cmd(self.POSC, 0x64, 0x03, 0x12, 0x81)
        self.write_cmd(self.DTCA, 0x85, 0x00, 0x78)
        self.write_cmd(self.PWCTRA, 0x39, 0x2C, 0x00, 0x34, 0x02)
        self.write_cmd(self.PUMPRC, 0x20)
        self.write_cmd(self.DTCB, 0x00, 0x00)
        self.write_cmd(self.PWCTR1, 0x23)
        self.write_cmd(self.PWCTR2, 0x10)
        self.write_cmd(self.VMCTR1, 0x3E, 0x28)
        self.write_cmd(self.VMCTR2, 0x86)
        self.write_cmd(self.MADCTL, self.rotation)
        self.write_cmd(self.VSCRSADD, 0x00)
        self.write_cmd(self.PIXFMT, 0x55)
        self.write_cmd(self.FRMCTR1, 0x00, 0x18)
        self.write_cmd(self.DFUNCTR, 0x08, 0x82, 0x27)
        self.write_cmd(self.ENABLE3G, 0x00)
        self.write_cmd(self.GAMMASET, 0x01)

        if gamma:
            self.write_cmd(
                self.GMCTRP1,
                0x0F, 0x31, 0x2B, 0x0C, 0x0E, 0x08,
                0x4E, 0xF1, 0x37, 0x07, 0x10, 0x03,
                0x0E, 0x09, 0x00
            )
            self.write_cmd(
                self.GMCTRN1,
                0x00, 0x0E, 0x14, 0x03, 0x11, 0x07,
                0x31, 0xC1, 0x48, 0x08, 0x0F, 0x0C,
                0x31, 0x36, 0x0F
            )

        self.write_cmd(self.SLPOUT)
        sleep(.1)
        self.write_cmd(self.DISPLAY_ON)
        sleep(.1)
        self.clear()

    def block(self, x0, y0, x1, y1, data):
        """Write a block of data to display."""
        if self.offset:
            x0 += self.x_offset
            x1 += self.x_offset
            y0 += self.y_offset
            y1 += self.y_offset

        self.write_cmd(
            self.SET_COLUMN,
            x0 >> 8, x0 & 0xff, x1 >> 8, x1 & 0xff
        )
        self.write_cmd(
            self.SET_PAGE,
            y0 >> 8, y0 & 0xff, y1 >> 8, y1 & 0xff
        )
        self.write_cmd(self.WRITE_RAM)
        self.write_data(data)

    def cleanup(self):
        """Clean up resources."""
        self.clear()
        self.display_off()
        self.spi.deinit()
        print('display off')

    def clear(self, color=0, hlines=8):
        """Clear display."""
        w = self.width
        h = self.height

        assert hlines > 0 and h % hlines == 0, (
            "hlines must be a non-zero factor of height."
        )

        if color:
            line = color.to_bytes(2, 'big') * (w * hlines)
        else:
            line = bytearray(w * 2 * hlines)

        for y in range(0, h, hlines):
            self.block(0, y, w - 1, y + hlines - 1, line)

    def display_off(self):
        """Turn display off."""
        self.write_cmd(self.DISPLAY_OFF)

    def display_on(self):
        """Turn display on."""
        self.write_cmd(self.DISPLAY_ON)

    def draw_circle(self, x0, y0, r, color):
        """Draw a circle."""
        f = 1 - r
        dx = 1
        dy = -r - r
        x = 0
        y = r

        self.draw_pixel(x0, y0 + r, color)
        self.draw_pixel(x0, y0 - r, color)
        self.draw_pixel(x0 + r, y0, color)
        self.draw_pixel(x0 - r, y0, color)

        while x < y:
            if f >= 0:
                y -= 1
                dy += 2
                f += dy

            x += 1
            dx += 2
            f += dx

            self.draw_pixel(x0 + x, y0 + y, color)
            self.draw_pixel(x0 - x, y0 + y, color)
            self.draw_pixel(x0 + x, y0 - y, color)
            self.draw_pixel(x0 - x, y0 - y, color)
            self.draw_pixel(x0 + y, y0 + x, color)
            self.draw_pixel(x0 - y, y0 + x, color)
            self.draw_pixel(x0 + y, y0 - x, color)
            self.draw_pixel(x0 - y, y0 - x, color)

    def draw_ellipse(self, x0, y0, a, b, color):
        """Draw an ellipse."""
        a2 = a * a
        b2 = b * b
        twoa2 = a2 + a2
        twob2 = b2 + b2
        x = 0
        y = b
        px = 0
        py = twoa2 * y

        self.draw_pixel(x0 + x, y0 + y, color)
        self.draw_pixel(x0 - x, y0 + y, color)
        self.draw_pixel(x0 + x, y0 - y, color)
        self.draw_pixel(x0 - x, y0 - y, color)

        p = round(b2 - (a2 * b) + (0.25 * a2))
        while px < py:
            x += 1
            px += twob2

            if p < 0:
                p += b2 + px
            else:
                y -= 1
                py -= twoa2
                p += b2 + px - py

            self.draw_pixel(x0 + x, y0 + y, color)
            self.draw_pixel(x0 - x, y0 + y, color)
            self.draw_pixel(x0 + x, y0 - y, color)
            self.draw_pixel(x0 - x, y0 - y, color)

        p = round(
            b2 * (x + 0.5) * (x + 0.5)
            + a2 * (y - 1) * (y - 1)
            - a2 * b2
        )

        while y > 0:
            y -= 1
            py -= twoa2

            if p > 0:
                p += a2 - py
            else:
                x += 1
                px += twob2
                p += a2 - py + px

            self.draw_pixel(x0 + x, y0 + y, color)
            self.draw_pixel(x0 - x, y0 + y, color)
            self.draw_pixel(x0 + x, y0 - y, color)
            self.draw_pixel(x0 - x, y0 - y, color)

    def draw_hline(self, x, y, w, color):
        """Draw a horizontal line."""
        if self.is_off_grid(x, y, x + w - 1, y):
            return

        line = color.to_bytes(2, 'big') * w
        self.block(x, y, x + w - 1, y, line)

    def draw_image(self, path, x=0, y=0, w=320, h=240):
        """Draw image from flash."""
        x2 = x + w - 1
        y2 = y + h - 1

        if self.is_off_grid(x, y, x2, y2):
            return

        with open(path, "rb") as f:
            chunk_height = 1024 // w
            chunk_count, remainder = divmod(h, chunk_height)
            chunk_size = chunk_height * w * 2
            chunk_y = y

            if chunk_count:
                for c in range(0, chunk_count):
                    buf = f.read(chunk_size)
                    self.block(
                        x, chunk_y, x2,
                        chunk_y + chunk_height - 1, buf
                    )
                    chunk_y += chunk_height

            if remainder:
                buf = f.read(remainder * w * 2)
                self.block(
                    x, chunk_y, x2,
                    chunk_y + remainder - 1, buf
                )

    def draw_letter(self, x, y, letter, font, color, background=0,
                    landscape=False, rotate_180=False):
        """Draw a letter."""
        buf, w, h = font.get_letter(
            letter, color, background, landscape
        )

        if rotate_180:
            new_buf = bytearray(len(buf))
            num_pixels = len(buf) // 2

            for i in range(num_pixels):
                new_idx = (num_pixels - 1 - i) * 2
                old_idx = i * 2
                new_buf[new_idx], new_buf[new_idx + 1] = (
                    buf[old_idx], buf[old_idx + 1]
                )

            buf = new_buf

        if w == 0:
            return w, h

        if landscape:
            y -= w

            if self.is_off_grid(x, y, x + h - 1, y + w - 1):
                return 0, 0

            self.block(x, y, x + h - 1, y + w - 1, buf)

        else:
            if self.is_off_grid(x, y, x + w - 1, y + h - 1):
                return 0, 0

            self.block(x, y, x + w - 1, y + h - 1, buf)

        return w, h

    def draw_line(self, x1, y1, x2, y2, color):
        """Draw a line using Bresenham's algorithm."""
        if y1 == y2:
            if x1 > x2:
                x1, x2 = x2, x1

            self.draw_hline(x1, y1, x2 - x1 + 1, color)
            return

        if x1 == x2:
            if y1 > y2:
                y1, y2 = y2, y1

            self.draw_vline(x1, y1, y2 - y1 + 1, color)
            return

        if self.is_off_grid(
            min(x1, x2), min(y1, y2),
            max(x1, x2), max(y1, y2)
        ):
            return

        dx = x2 - x1
        dy = y2 - y1
        is_steep = abs(dy) > abs(dx)

        if is_steep:
            x1, y1 = y1, x1
            x2, y2 = y2, x2

        if x1 > x2:
            x1, x2 = x2, x1
            y1, y2 = y2, y1

        dx = x2 - x1
        dy = y2 - y1
        error = dx >> 1
        ystep = 1 if y1 < y2 else -1
        y = y1

        for x in range(x1, x2 + 1):
            if not is_steep:
                self.draw_pixel(x, y, color)
            else:
                self.draw_pixel(y, x, color)

            error -= abs(dy)

            if error < 0:
                y += ystep
                error += dx

    def draw_lines(self, coords, color):
        """Draw multiple lines."""
        x1, y1 = coords[0]

        for i in range(1, len(coords)):
            x2, y2 = coords[i]
            self.draw_line(x1, y1, x2, y2, color)
            x1, y1 = x2, y2

    def draw_pixel(self, x, y, color):
        """Draw a single pixel."""
        if self.is_off_grid(x, y, x, y):
            return

        self.block(x, y, x, y, color.to_bytes(2, 'big'))

    def draw_polygon(self, sides, x0, y0, r, color, rotate=0):
        """Draw an n-sided regular polygon."""
        coords = []
        theta = radians(rotate)
        n = sides + 1

        for s in range(n):
            t = 2.0 * pi * s / sides + theta
            coords.append([
                int(r * cos(t) + x0),
                int(r * sin(t) + y0)
            ])

        self.draw_lines(coords, color=color)

    def draw_rectangle(self, x, y, w, h, color):
        """Draw a rectangle."""
        x2 = x + w - 1
        y2 = y + h - 1

        self.draw_hline(x, y, w, color)
        self.draw_hline(x, y2, w, color)
        self.draw_vline(x, y, h, color)
        self.draw_vline(x2, y, h, color)

    def draw_sprite(self, buf, x, y, w, h):
        """Draw a sprite."""
        x2 = x + w - 1
        y2 = y + h - 1

        if self.is_off_grid(x, y, x2, y2):
            return

        self.block(x, y, x2, y2, buf)

    def draw_text(self, x, y, text, font, color, background=0,
                  landscape=False, rotate_180=False, spacing=1):
        """Draw text."""
        iterable_text = reversed(text) if rotate_180 else text

        for letter in iterable_text:
            w, h = self.draw_letter(
                x, y, letter, font, color, background,
                landscape, rotate_180
            )

            if w == 0 or h == 0:
                print(
                    'Invalid width {0} or height {1}'.format(w, h)
                )
                return

            if landscape:
                if spacing:
                    self.fill_hrect(
                        x, y - w - spacing,
                        h, spacing, background
                    )

                y -= (w + spacing)

            else:
                if spacing:
                    self.fill_hrect(
                        x + w, y, spacing, h, background
                    )

                x += (w + spacing)

    def draw_text8x8(self, x, y, text, color, background=0, rotate=0):
        """Draw text using built-in MicroPython 8x8 bit font."""
        w = len(text) * 8
        h = 8

        if self.is_off_grid(x, y, x + 7, y + 7):
            return

        buf = bytearray(w * 16)
        fbuf = FrameBuffer(buf, w, h, RGB565)

        if background != 0:
            b_color = (
                ((background & 0xFF) << 8)
                | ((background & 0xFF00) >> 8)
            )
            fbuf.fill(b_color)

        t_color = (
            ((color & 0xFF) << 8)
            | ((color & 0xFF00) >> 8)
        )
        fbuf.text(text, 0, 0, t_color)

        if rotate == 0:
            self.block(x, y, x + w - 1, y + (h - 1), buf)

        elif rotate == 90:
            buf2 = bytearray(w * 16)
            fbuf2 = FrameBuffer(buf2, h, w, RGB565)

            for y1 in range(h):
                for x1 in range(w):
                    fbuf2.pixel(
                        y1, x1,
                        fbuf.pixel(x1, (h - 1) - y1)
                    )

            self.block(x, y, x + (h - 1), y + w - 1, buf2)

        elif rotate == 180:
            buf2 = bytearray(w * 16)
            fbuf2 = FrameBuffer(buf2, w, h, RGB565)

            for y1 in range(h):
                for x1 in range(w):
                    fbuf2.pixel(
                        x1, y1,
                        fbuf.pixel(
                            (w - 1) - x1,
                            (h - 1) - y1
                        )
                    )

            self.block(x, y, x + w - 1, y + (h - 1), buf2)

        elif rotate == 270:
            buf2 = bytearray(w * 16)
            fbuf2 = FrameBuffer(buf2, h, w, RGB565)

            for y1 in range(h):
                for x1 in range(w):
                    fbuf2.pixel(
                        y1, x1,
                        fbuf.pixel((w - 1) - x1, y1)
                    )

            self.block(x, y, x + (h - 1), y + w - 1, buf2)

    def draw_vline(self, x, y, h, color):
        """Draw a vertical line."""
        if self.is_off_grid(x, y, x, y + h - 1):
            return

        line = color.to_bytes(2, 'big') * h
        self.block(x, y, x, y + h - 1, line)

    def fill_circle(self, x0, y0, r, color):
        """Draw a filled circle."""
        f = 1 - r
        dx = 1
        dy = -r - r
        x = 0
        y = r

        self.draw_vline(x0, y0 - r, 2 * r + 1, color)

        while x < y:
            if f >= 0:
                y -= 1
                dy += 2
                f += dy

            x += 1
            dx += 2
            f += dx

            self.draw_vline(x0 + x, y0 - y, 2 * y + 1, color)
            self.draw_vline(x0 - x, y0 - y, 2 * y + 1, color)
            self.draw_vline(x0 - y, y0 - x, 2 * x + 1, color)
            self.draw_vline(x0 + y, y0 - x, 2 * x + 1, color)

    def fill_ellipse(self, x0, y0, a, b, color):
        """Draw a filled ellipse."""
        a2 = a * a
        b2 = b * b
        twoa2 = a2 + a2
        twob2 = b2 + b2
        x = 0
        y = b
        px = 0
        py = twoa2 * y

        self.draw_line(x0, y0 - y, x0, y0 + y, color)

        p = round(b2 - (a2 * b) + (0.25 * a2))

        while px < py:
            x += 1
            px += twob2

            if p < 0:
                p += b2 + px
            else:
                y -= 1
                py -= twoa2
                p += b2 + px - py

            self.draw_line(
                x0 + x, y0 - y, x0 + x, y0 + y, color
            )
            self.draw_line(
                x0 - x, y0 - y, x0 - x, y0 + y, color
            )

        p = round(
            b2 * (x + 0.5) * (x + 0.5)
            + a2 * (y - 1) * (y - 1)
            - a2 * b2
        )

        while y > 0:
            y -= 1
            py -= twoa2

            if p > 0:
                p += a2 - py
            else:
                x += 1
                px += twob2
                p += a2 - py + px

            self.draw_line(
                x0 + x, y0 - y, x0 + x, y0 + y, color
            )
            self.draw_line(
                x0 - x, y0 - y, x0 - x, y0 + y, color
            )

    def fill_hrect(self, x, y, w, h, color):
        """Draw a filled rectangle optimized for horizontal drawing."""
        if self.is_off_grid(x, y, x + w - 1, y + h - 1):
            return

        chunk_height = 1024 // w
        chunk_count, remainder = divmod(h, chunk_height)
        chunk_size = chunk_height * w
        chunk_y = y

        if chunk_count:
            buf = color.to_bytes(2, 'big') * chunk_size

            for c in range(0, chunk_count):
                self.block(
                    x, chunk_y, x + w - 1,
                    chunk_y + chunk_height - 1, buf
                )
                chunk_y += chunk_height

        if remainder:
            buf = color.to_bytes(2, 'big') * remainder * w
            self.block(
                x, chunk_y, x + w - 1,
                chunk_y + remainder - 1, buf
            )

    def fill_rectangle(self, x, y, w, h, color):
        """Draw a filled rectangle."""
        if self.is_off_grid(x, y, x + w - 1, y + h - 1):
            return

        if w > h:
            self.fill_hrect(x, y, w, h, color)
        else:
            self.fill_vrect(x, y, w, h, color)

    def fill_polygon(self, sides, x0, y0, r, color, rotate=0):
        """Draw a filled n-sided regular polygon."""
        coords = []
        theta = radians(rotate)
        n = sides + 1

        for s in range(n):
            t = 2.0 * pi * s / sides + theta
            coords.append([
                int(r * cos(t) + x0),
                int(r * sin(t) + y0)
            ])

        x1, y1 = coords[0]
        xdict = {y1: [x1, x1]}

        for row in coords[1:]:
            x2, y2 = row
            xprev, yprev = x2, y2

            if y1 == y2:
                if x1 > x2:
                    x1, x2 = x2, x1

                if y1 in xdict:
                    xdict[y1] = [
                        min(x1, xdict[y1][0]),
                        max(x2, xdict[y1][1])
                    ]
                else:
                    xdict[y1] = [x1, x2]

                x1, y1 = xprev, yprev
                continue

            dx = x2 - x1
            dy = y2 - y1
            is_steep = abs(dy) > abs(dx)

            if is_steep:
                x1, y1 = y1, x1
                x2, y2 = y2, x2

            if x1 > x2:
                x1, x2 = x2, x1
                y1, y2 = y2, y1

            dx = x2 - x1
            dy = y2 - y1
            error = dx >> 1
            ystep = 1 if y1 < y2 else -1
            y = y1

            for x in range(x1, x2 + 1):
                if is_steep:
                    if x in xdict:
                        xdict[x] = [
                            min(y, xdict[x][0]),
                            max(y, xdict[x][1])
                        ]
                    else:
                        xdict[x] = [y, y]
                else:
                    if y in xdict:
                        xdict[y] = [
                            min(x, xdict[y][0]),
                            max(x, xdict[y][1])
                        ]
                    else:
                        xdict[y] = [x, x]

                error -= abs(dy)

                if error < 0:
                    y += ystep
                    error += dx

            x1, y1 = xprev, yprev

        for y, x in xdict.items():
            self.draw_hline(
                x[0], y, x[1] - x[0] + 2, color
            )

    def fill_vrect(self, x, y, w, h, color):
        """Draw a filled rectangle optimized for vertical drawing."""
        if self.is_off_grid(x, y, x + w - 1, y + h - 1):
            return

        chunk_width = 1024 // h
        chunk_count, remainder = divmod(w, chunk_width)
        chunk_size = chunk_width * h
        chunk_x = x

        if chunk_count:
            buf = color.to_bytes(2, 'big') * chunk_size

            for c in range(0, chunk_count):
                self.block(
                    chunk_x, y,
                    chunk_x + chunk_width - 1,
                    y + h - 1, buf
                )
                chunk_x += chunk_width

        if remainder:
            buf = color.to_bytes(2, 'big') * remainder * h
            self.block(
                chunk_x, y,
                chunk_x + remainder - 1,
                y + h - 1, buf
            )

    def invert(self, enable=True):
        """Enable or disable inversion of display colors."""
        if enable:
            self.write_cmd(self.INVON)
        else:
            self.write_cmd(self.INVOFF)

    def is_off_grid(self, xmin, ymin, xmax, ymax):
        """Check if coordinates extend past display boundaries."""
        if xmin < 0:
            print(
                'x-coordinate: {0} below minimum of 0.'.format(xmin)
            )
            return True

        if ymin < 0:
            print(
                'y-coordinate: {0} below minimum of 0.'.format(ymin)
            )
            return True

        if xmax >= self.width:
            print(
                'x-coordinate: {0} above maximum of {1}.'.format(
                    xmax, self.width - 1
                )
            )
            return True

        if ymax >= self.height:
            print(
                'y-coordinate: {0} above maximum of {1}.'.format(
                    ymax, self.height - 1
                )
            )
            return True

        return False

    def load_sprite(self, path, w, h):
        """Load sprite image."""
        buf_size = w * h * 2

        with open(path, "rb") as f:
            return f.read(buf_size)

    def reset_noop(self):
        """Skip hardware reset when rst is None."""
        pass

    def reset_cpy(self):
        """Perform reset using CircuitPython."""
        if self.rst is None:
            return

        self.rst.value = False
        sleep(.05)
        self.rst.value = True
        sleep(.05)

    def reset_mpy(self):
        """Perform reset using MicroPython."""
        if self.rst is None:
            return

        self.rst(0)
        sleep(.05)
        self.rst(1)
        sleep(.05)

    def scroll(self, y):
        """Scroll display vertically."""
        self.write_cmd(self.VSCRSADD, y >> 8, y & 0xFF)

    def set_scroll(self, top, bottom):
        """Set the height of the top and bottom scroll margins."""
        if top + bottom <= self.height:
            middle = self.height - (top + bottom)

            self.write_cmd(
                self.VSCRDEF,
                top >> 8,
                top & 0xFF,
                middle >> 8,
                middle & 0xFF,
                bottom >> 8,
                bottom & 0xFF
            )

    def sleep(self, enable=True):
        """Enter or exit sleep mode."""
        if enable:
            self.write_cmd(self.SLPIN)
        else:
            self.write_cmd(self.SLPOUT)

    def write_cmd_mpy(self, command, *args):
        """Write command to display using MicroPython."""
        self.dc(0)
        self.cs(0)
        self.spi.write(bytearray([command]))
        self.cs(1)

        if len(args) > 0:
            self.write_data(bytearray(args))

    def write_cmd_cpy(self, command, *args):
        """Write command to display using CircuitPython."""
        self.dc.value = False
        self.cs.value = False

        while not self.spi.try_lock():
            pass

        self.spi.write(bytearray([command]))
        self.spi.unlock()
        self.cs.value = True

        if len(args) > 0:
            self.write_data(bytearray(args))

    def write_data_mpy(self, data):
        """Write data using MicroPython."""
        self.dc(1)
        self.cs(0)
        self.spi.write(data)
        self.cs(1)

    def write_data_cpy(self, data):
        """Write data using CircuitPython."""
        self.dc.value = True
        self.cs.value = False

        while not self.spi.try_lock():
            pass

        self.spi.write(data)
        self.spi.unlock()
        self.cs.value = True
