
from machine import Pin, SPI, ADC, I2C
from ili9341 import Display, color565
import struct, time, os, sdcard, sys, framebuf, math


# Hardware setup

lcd1_cs = Pin(7, Pin.OUT, value=1)
lcd2_cs = Pin(1, Pin.OUT, value=1)
sd_cs = Pin(9, Pin.OUT, value=1)
gsr_cs = Pin(10, Pin.OUT, value=1)

spi = SPI(
    1,
    baudrate=40000000,
    polarity=0,
    phase=0,
    sck=Pin(4),
    mosi=Pin(6),
    miso=Pin(5)
)


def deselect_spi_devices():
    lcd1_cs.value(1)
    lcd2_cs.value(1)
    sd_cs.value(1)
    gsr_cs.value(1)


def print_spi_pin_states(label):
    print(label)
    print("  lcd1 cs gpio7:", lcd1_cs.value())
    print("  lcd2 cs gpio1:", lcd2_cs.value())
    print("  sd cs gpio9:", sd_cs.value())
    print("  gsr cs gpio10:", gsr_cs.value())


# Shutdown button

shutdown_button = Pin(20, Pin.IN, Pin.PULL_UP)

SHUTDOWN_HOLD_MS = 3000
shutdown_button_since = None
shutdown_requested = False


def check_shutdown_button():
    global shutdown_button_since

    current_ms = time.ticks_ms()

    if shutdown_button.value() == 0:
        if shutdown_button_since is None:
            shutdown_button_since = current_ms
        elif time.ticks_diff(
            current_ms,
            shutdown_button_since
        ) >= SHUTDOWN_HOLD_MS:
            return True
    else:
        shutdown_button_since = None

    return False


# Status logging

logged_states = {}


def log_state(key, value, label):
    previous = logged_states.get(key, None)

    if previous != value:
        logged_states[key] = value
        print(label + ":", value)


def log_error_state(key, error, label):
    error_text = type(error).__name__ + ": " + str(error)
    log_state(key, error_text, label)


def clear_error_state(key):
    if key in logged_states:
        del logged_states[key]


# Displays

display = Display(
    spi,
    dc=Pin(8),
    cs=lcd1_cs,
    rst=None,
    width=320,
    height=240,
    rotation=90
)

display2 = Display(
    spi,
    dc=Pin(8),
    cs=lcd2_cs,
    rst=None,
    width=320,
    height=240,
    rotation=90
)

black = color565(0, 0, 0)
white = color565(255, 255, 255)
green = color565(0, 255, 100)
cyan = color565(0, 210, 255)
red = color565(255, 60, 60)
yellow = color565(255, 220, 0)
gray = color565(60, 60, 60)
dark = color565(30, 30, 30)
glow_gray = color565(65, 65, 65)


# Drawing helpers

def clamp(val, low, high):
    return max(low, min(high, val))


def draw_large_text(target_display, text, x, y, foreground,
                    background, scale=2):
    text_width = len(text) * 8
    text_height = 8

    mono_buffer = bytearray(
        ((text_width + 7) // 8) * text_height
    )

    mono = framebuf.FrameBuffer(
        mono_buffer,
        text_width,
        text_height,
        framebuf.MONO_HLSB
    )

    mono.fill(0)
    mono.text(text, 0, 0, 1)

    output_width = text_width * scale
    output_height = text_height * scale
    output = bytearray(output_width * output_height * 2)

    for source_y in range(text_height):
        for source_x in range(text_width):
            pixel_color = (
                foreground
                if mono.pixel(source_x, source_y)
                else background
            )

            high_byte = (pixel_color >> 8) & 0xFF
            low_byte = pixel_color & 0xFF

            for dy in range(scale):
                for dx in range(scale):
                    dest_x = source_x * scale + dx
                    dest_y = source_y * scale + dy
                    offset = (
                        (dest_y * output_width + dest_x) * 2
                    )

                    output[offset] = high_byte
                    output[offset + 1] = low_byte

    target_display.draw_sprite(
        output,
        x,
        y,
        output_width,
        output_height
    )


def draw_thick_line(target_display, x1, y1, x2, y2, color):
    dx = x2 - x1
    dy = y2 - y1

    if abs(dx) >= abs(dy):
        offset_x = 0
        offset_y = 1
    else:
        offset_x = 1
        offset_y = 0

    target_display.draw_line(
        x1, y1,
        x2, y2,
        color
    )

    target_display.draw_line(
        x1 + offset_x,
        y1 + offset_y,
        x2 + offset_x,
        y2 + offset_y,
        color
    )


def draw_line_arrow(target_display, points, color):
    for index in range(len(points) - 1):
        start = points[index]
        end = points[index + 1]

        draw_thick_line(
            target_display,
            start[0], start[1],
            end[0], end[1],
            color
        )

    previous = points[-2]
    tip = points[-1]

    dx = tip[0] - previous[0]
    dy = tip[1] - previous[1]

    length = math.sqrt(dx * dx + dy * dy)

    if length <= 0:
        return

    unit_x = dx / length
    unit_y = dy / length

    arrow_length = 7.0
    arrow_width = 3.5

    base_x = tip[0] - unit_x * arrow_length
    base_y = tip[1] - unit_y * arrow_length

    perpendicular_x = -unit_y
    perpendicular_y = unit_x

    left_x = int(base_x + perpendicular_x * arrow_width + 0.5)
    left_y = int(base_y + perpendicular_y * arrow_width + 0.5)

    right_x = int(base_x - perpendicular_x * arrow_width + 0.5)
    right_y = int(base_y - perpendicular_y * arrow_width + 0.5)

    draw_thick_line(
        target_display,
        tip[0], tip[1],
        left_x, left_y,
        color
    )

    draw_thick_line(
        target_display,
        tip[0], tip[1],
        right_x, right_y,
        color
    )


def draw_heptagon_logo(target_display):
    target_display.clear(black)

    vertices = (
        (160, 15),
        (245, 53),
        (265, 142),
        (211, 218),
        (109, 218),
        (55, 142),
        (75, 53)
    )

    for index in range(7):
        start = vertices[index]
        end = vertices[(index + 1) % 7]

        target_display.draw_line(
            start[0],
            start[1],
            end[0],
            end[1],
            white
        )

    graph_one = (
        (91, 174),
        (111, 151),
        (132, 161),
        (153, 130),
        (176, 139),
        (199, 103),
        (224, 91)
    )

    graph_two = (
        (91, 190),
        (113, 170),
        (135, 178),
        (157, 151),
        (180, 158),
        (204, 126),
        (228, 116)
    )

    graph_three = (
        (99, 202),
        (121, 185),
        (143, 192),
        (165, 170),
        (188, 177),
        (211, 150),
        (231, 140)
    )

    draw_line_arrow(target_display, graph_one, white)
    draw_line_arrow(target_display, graph_two, white)
    draw_line_arrow(target_display, graph_three, white)

    target_display.draw_text8x8(
        92, 57, "R", glow_gray, black
    )

    target_display.draw_text8x8(
        90, 57, "R", glow_gray, black
    )

    target_display.draw_text8x8(
        91, 56, "R", glow_gray, black
    )

    target_display.draw_text8x8(
        91, 58, "R", glow_gray, black
    )

    draw_large_text(
        target_display,
        "R",
        81,
        55,
        white,
        black,
        2
    )


# SD card logging

sd = None
sd_mounted = False
log_file = None
log_path = ""
log_folder = ""
logging_enabled = False
logged_rows = 0
logged_bytes = 0

REPLAY_BUFFER_SIZE = 4096
REPLAY_WRITE_INTERVAL_MS = 1000
REPLAY_FLUSH_INTERVAL_MS = 2000

replay_buffer = bytearray(REPLAY_BUFFER_SIZE)
replay_buffer_length = 0

last_replay_write_ms = time.ticks_ms()
last_flush_ms = time.ticks_ms()

start_us = None

print("")
print("initializing microsd graph replay logging")

try:
    deselect_spi_devices()

    spi.init(
        baudrate=100000,
        polarity=0,
        phase=0
    )

    idle_response = spi.read(10, 0xFF)

    log_state(
        "spi_idle_miso",
        all(value == 0xFF for value in idle_response),
        "spi idle miso all high"
    )

    deselect_spi_devices()

    spi.init(
        baudrate=10000000,
        polarity=0,
        phase=0
    )

    sd = sdcard.SDCard(spi, sd_cs)
    os.mount(sd, "/sd")
    sd_mounted = True

    log_state("sd_mounted", True, "microsd mounted")

    root_contents = os.listdir("/sd")
    log_number = 1

    while True:
        test_folder = "/sd/log" + str(log_number)

        if test_folder not in root_contents:
            log_folder = test_folder
            break

        log_number += 1

    os.mkdir(log_folder)

    log_path = log_folder + "/replay.csv"
    log_file = open(log_path, "wb")

    header = (
        "elapsed_us,"
        "channel,"
        "graph_x,"
        "graph_y,"
        "value,"
        "raw_value,"
        "bpm,"
        "respiration_phase\n"
    )

    log_file.write(header.encode("utf-8"))
    log_file.flush()

    try:
        os.sync()
    except Exception:
        pass

    logging_enabled = True

    log_state("sd_logging", True, "sd graph replay logging")
    print("replay csv file:", log_path)

except Exception as e:
    log_state(
        "sd_setup_error",
        type(e).__name__ + ": " + str(e),
        "microsd initialization error"
    )

    sd_mounted = False
    logging_enabled = False

    if log_file is not None:
        try:
            log_file.close()
        except Exception:
            pass

    log_file = None

finally:
    spi.init(
        baudrate=40000000,
        polarity=0,
        phase=0
    )
    deselect_spi_devices()

print("")


# Stretchpad

stretchpad = ADC(Pin(0))
stretchpad.atten(ADC.ATTN_11DB)

STRETCH_SUPPLY_VOLTAGE = 3.3
STRETCH_PULLDOWN_KOHM = 10.0

STRETCH_RESISTANCE_MIN = 10.0
STRETCH_RESISTANCE_MAX = 1000.0

STRETCH_ADC_FALLBACK_FULL_SCALE_MV = 2500.0

stretch_voltage = 0.0
stretch_resistance = 0.0
stretch_baseline = 0.0
stretch_delta = 0.0

stretch_has_calibrated_voltage = hasattr(
    stretchpad,
    "read_uv"
)


def read_stretchpad():
    return stretchpad.read()


def read_stretchpad_voltage(raw):
    if stretch_has_calibrated_voltage:
        try:
            voltage = stretchpad.read_uv() / 1000000.0
            return clamp(
                voltage,
                0.0,
                STRETCH_SUPPLY_VOLTAGE
            )
        except Exception:
            pass

    voltage = (
        (raw / 4095.0) *
        (STRETCH_ADC_FALLBACK_FULL_SCALE_MV / 1000.0)
    )

    return clamp(
        voltage,
        0.0,
        STRETCH_SUPPLY_VOLTAGE
    )


def stretch_resistance_from_voltage(voltage):
    if voltage <= 0.001:
        return STRETCH_RESISTANCE_MAX

    if voltage >= STRETCH_SUPPLY_VOLTAGE:
        return STRETCH_RESISTANCE_MIN

    resistance = (
        STRETCH_PULLDOWN_KOHM *
        (STRETCH_SUPPLY_VOLTAGE / voltage - 1.0)
    )

    return clamp(
        resistance,
        STRETCH_RESISTANCE_MIN,
        STRETCH_RESISTANCE_MAX
    )


def stretch_resistance_from_raw(raw):
    voltage = read_stretchpad_voltage(raw)
    resistance = stretch_resistance_from_voltage(voltage)
    return voltage, resistance


# GSR sensor

GSR_SPI_BAUDRATE = 1000000
GSR_REFERENCE_VOLTAGE = 4.096
GSR_ELECTRODE_VOLTAGE = 3.3
GSR_FIXED_RESISTOR_KOHM = 100.0

GSR_RESISTANCE_MIN = 10.0
GSR_RESISTANCE_MAX = 1000.0


def read_gsr():
    deselect_spi_devices()

    try:
        spi.init(
            baudrate=GSR_SPI_BAUDRATE,
            polarity=0,
            phase=0
        )

        gsr_cs.value(0)
        time.sleep_us(2)

        response = spi.read(2, 0x00)
        gsr_cs.value(1)

        raw_response = (
            (response[0] << 8) |
            response[1]
        )

        return (raw_response >> 1) & 0x0FFF

    finally:
        gsr_cs.value(1)

        spi.init(
            baudrate=40000000,
            polarity=0,
            phase=0
        )

        deselect_spi_devices()


def gsr_voltage_from_adc(gsr_adc):
    return (
        (gsr_adc / 4096.0) *
        GSR_REFERENCE_VOLTAGE
    )


def gsr_resistance_from_voltage(voltage):
    if voltage <= 0.001:
        return GSR_RESISTANCE_MAX

    if voltage >= GSR_ELECTRODE_VOLTAGE:
        return GSR_RESISTANCE_MIN

    resistance = (
        GSR_FIXED_RESISTOR_KOHM *
        (GSR_ELECTRODE_VOLTAGE - voltage) /
        voltage
    )

    return clamp(
        resistance,
        GSR_RESISTANCE_MIN,
        GSR_RESISTANCE_MAX
    )


def gsr_graph_position(resistance):
    scaled = (
        (resistance - GSR_RESISTANCE_MIN) /
        (GSR_RESISTANCE_MAX - GSR_RESISTANCE_MIN)
    )

    scaled = clamp(scaled, 0.0, 1.0)

    graph_bottom = gsr_y + gsr_h - 2
    graph_height = gsr_h - 4

    return graph_bottom - int(
        scaled * graph_height
    )


# I2C sensors

i2c = I2C(
    0,
    scl=Pin(3),
    sda=Pin(2),
    freq=400000
)

i2c_devices = i2c.scan()

mpu_addr = 0x68
mpu2_addr = 0x69
max30102_addr = 0x57

has_mpu = mpu_addr in i2c_devices
has_mpu2 = mpu2_addr in i2c_devices
has_max30102 = max30102_addr in i2c_devices

log_state("left_mpu", has_mpu, "left mpu6050 connected")
log_state("right_mpu", has_mpu2, "right mpu6050 connected")
log_state("max30102_detected", has_max30102, "max30102 detected")


# MPU6050 setup

if has_mpu:
    i2c.writeto_mem(mpu_addr, 0x6B, b'\x00')

if has_mpu2:
    i2c.writeto_mem(mpu2_addr, 0x6B, b'\x00')


# MAX30102 setup

MAX30102_REG_INT_STATUS_1 = 0x00
MAX30102_REG_INT_STATUS_2 = 0x01

MAX30102_REG_FIFO_WR_PTR = 0x04
MAX30102_REG_OVF_COUNTER = 0x05
MAX30102_REG_FIFO_RD_PTR = 0x06
MAX30102_REG_FIFO_DATA = 0x07

MAX30102_REG_FIFO_CONFIG = 0x08
MAX30102_REG_MODE_CONFIG = 0x09
MAX30102_REG_SPO2_CONFIG = 0x0A

MAX30102_REG_LED1_PA = 0x0C
MAX30102_REG_LED2_PA = 0x0D

MAX30102_REG_PART_ID = 0xFF

MAX30102_FIFO_SIZE = 32
MAX30102_FIFO_MASK = 0x1F

MAX30102_SAMPLE_RATE = 100
MAX30102_SAMPLE_PERIOD_MS = (
    1000.0 / MAX30102_SAMPLE_RATE
)

max30102_part_id = 0
max30102_ready = False


def max30102_write(register, value):
    i2c.writeto_mem(
        max30102_addr,
        register,
        bytes([value & 0xFF])
    )


def max30102_read(register, length=1):
    return i2c.readfrom_mem(
        max30102_addr,
        register,
        length
    )


def initialize_max30102():
    global max30102_part_id
    global max30102_ready

    max30102_ready = False

    try:
        max30102_part_id = max30102_read(
            MAX30102_REG_PART_ID,
            1
        )[0]

        if max30102_part_id != 0x15:
            log_state(
                "max30102_init_error",
                "incorrect part id: " + hex(max30102_part_id),
                "max30102 initialization"
            )
            return False

        max30102_write(MAX30102_REG_MODE_CONFIG, 0x40)
        time.sleep_ms(100)

        max30102_read(MAX30102_REG_INT_STATUS_1, 1)
        max30102_read(MAX30102_REG_INT_STATUS_2, 1)

        max30102_write(MAX30102_REG_FIFO_WR_PTR, 0x00)
        max30102_write(MAX30102_REG_OVF_COUNTER, 0x00)
        max30102_write(MAX30102_REG_FIFO_RD_PTR, 0x00)

        max30102_write(MAX30102_REG_FIFO_CONFIG, 0x0F)
        max30102_write(MAX30102_REG_SPO2_CONFIG, 0x27)
        max30102_write(MAX30102_REG_LED1_PA, 0x24)
        max30102_write(MAX30102_REG_LED2_PA, 0x00)
        max30102_write(MAX30102_REG_MODE_CONFIG, 0x02)

        time.sleep_ms(50)

        write_pointer = max30102_read(
            MAX30102_REG_FIFO_WR_PTR,
            1
        )[0] & MAX30102_FIFO_MASK

        max30102_write(
            MAX30102_REG_FIFO_RD_PTR,
            write_pointer
        )

        max30102_ready = True

        clear_error_state("max30102_init_error")
        log_state("max30102_ready", True, "max30102 ready")

        return True

    except Exception as e:
        log_error_state(
            "max30102_init_error",
            e,
            "max30102 initialization error"
        )
        return False


if has_max30102:
    has_max30102 = initialize_max30102()


# MAX30102 FIFO reading

def reset_max30102_fifo():
    try:
        write_pointer = max30102_read(
            MAX30102_REG_FIFO_WR_PTR,
            1
        )[0] & MAX30102_FIFO_MASK

        max30102_write(
            MAX30102_REG_FIFO_RD_PTR,
            write_pointer
        )

        max30102_write(MAX30102_REG_OVF_COUNTER, 0x00)

        clear_error_state("max30102_fifo_reset_error")
        return True

    except Exception as e:
        log_error_state(
            "max30102_fifo_reset_error",
            e,
            "max30102 fifo reset error"
        )
        return False


def read_max30102_samples():
    if not has_max30102 or not max30102_ready:
        return []

    samples = []

    try:
        overflow = max30102_read(
            MAX30102_REG_OVF_COUNTER,
            1
        )[0] & MAX30102_FIFO_MASK

        if overflow > 0:
            reset_max30102_fifo()
            return []

        write_pointer = max30102_read(
            MAX30102_REG_FIFO_WR_PTR,
            1
        )[0] & MAX30102_FIFO_MASK

        read_pointer = max30102_read(
            MAX30102_REG_FIFO_RD_PTR,
            1
        )[0] & MAX30102_FIFO_MASK

        available = (
            write_pointer - read_pointer
        ) & MAX30102_FIFO_MASK

        if available == 0:
            clear_error_state("max30102_fifo_read_error")
            return []

        for _ in range(available):
            raw = max30102_read(
                MAX30102_REG_FIFO_DATA,
                3
            )

            red_sample = (
                ((raw[0] & 0x03) << 16) |
                (raw[1] << 8) |
                raw[2]
            )

            samples.append(red_sample)

        clear_error_state("max30102_fifo_read_error")
        return samples

    except Exception as e:
        log_error_state(
            "max30102_fifo_read_error",
            e,
            "max30102 fifo read error"
        )
        return []


# Heart-rate processing

red_dc = None
red_ac = 0.0
red_ac_filtered = 0.0
red_ac_peak = 100.0

beat_active = False
last_beat_sample_ms = None

sample_counter = 0
bpm = 0
red_sample_value = 0

RED_DC_ALPHA = 0.01
RED_FILTER_ALPHA = 0.25

RED_MIN_BEAT_AMPLITUDE = 50.0
RED_BEAT_THRESHOLD_RATIO = 0.45
RED_BEAT_RELEASE_RATIO = 0.15

RED_PEAK_DECAY = 0.995

RED_MIN_BEAT_INTERVAL_MS = 300.0
RED_MAX_BEAT_INTERVAL_MS = 2000.0

HR_INTERVAL_HISTORY_SIZE = 4
hr_interval_history = []


def reset_pulse_detection():
    global red_dc
    global red_ac
    global red_ac_filtered
    global red_ac_peak
    global beat_active
    global last_beat_sample_ms
    global sample_counter
    global bpm
    global red_sample_value
    global hr_interval_history

    red_dc = None
    red_ac = 0.0
    red_ac_filtered = 0.0
    red_ac_peak = 100.0

    beat_active = False
    last_beat_sample_ms = None

    sample_counter = 0
    bpm = 0
    red_sample_value = 0
    hr_interval_history = []


def process_max30102_sample(red_sample):
    global red_dc
    global red_ac
    global red_ac_filtered
    global red_ac_peak
    global beat_active
    global last_beat_sample_ms
    global sample_counter
    global bpm
    global red_sample_value
    global hr_interval_history

    red_sample_value = red_sample
    sample_counter += 1

    sample_time_ms = (
        sample_counter *
        MAX30102_SAMPLE_PERIOD_MS
    )

    if red_sample < 10000:
        red_ac = 0.0
        red_ac_filtered = 0.0
        bpm = 0
        beat_active = False
        last_beat_sample_ms = None
        red_dc = None
        red_ac_peak = 100.0
        hr_interval_history = []
        return

    if red_dc is None:
        red_dc = float(red_sample)
        red_ac = 0.0
        red_ac_filtered = 0.0
        red_ac_peak = 100.0
        return

    red_dc += (
        RED_DC_ALPHA *
        (red_sample - red_dc)
    )

    red_ac = red_sample - red_dc

    red_ac_filtered += (
        RED_FILTER_ALPHA *
        (red_ac - red_ac_filtered)
    )

    red_ac_peak = max(
        100.0,
        red_ac_peak * RED_PEAK_DECAY,
        abs(red_ac_filtered)
    )

    beat_threshold = max(
        RED_MIN_BEAT_AMPLITUDE,
        red_ac_peak * RED_BEAT_THRESHOLD_RATIO
    )

    if (
        red_ac_filtered > beat_threshold and
        not beat_active
    ):
        beat_active = True

        if last_beat_sample_ms is not None:
            dt = (
                sample_time_ms -
                last_beat_sample_ms
            )

            if (
                RED_MIN_BEAT_INTERVAL_MS < dt <
                RED_MAX_BEAT_INTERVAL_MS
            ):
                hr_interval_history.append(dt)

                if len(hr_interval_history) > HR_INTERVAL_HISTORY_SIZE:
                    hr_interval_history.pop(0)

                average_interval = (
                    sum(hr_interval_history) /
                    len(hr_interval_history)
                )

                bpm = int(
                    (60000.0 / average_interval) + 0.5
                )

        last_beat_sample_ms = sample_time_ms

    elif (
        red_ac_filtered <
        red_ac_peak * RED_BEAT_RELEASE_RATIO
    ):
        beat_active = False

    if last_beat_sample_ms is not None:
        time_since_beat = (
            sample_time_ms -
            last_beat_sample_ms
        )

        if time_since_beat > 3000:
            bpm = 0
            hr_interval_history = []


# Leg movement

def read_mpu_acceleration(address):
    raw = i2c.readfrom_mem(address, 0x3B, 6)

    ax, ay, az = [
        value / 16384.0
        for value in struct.unpack('>hhh', raw)
    ]

    return [ax, ay, az]


prev_left = [0.0, 0.0, 1.0]
prev_right = [0.0, 0.0, 1.0]

if has_mpu:
    prev_left = read_mpu_acceleration(mpu_addr)

if has_mpu2:
    prev_right = read_mpu_acceleration(mpu2_addr)


def read_mpu_motion(address, previous):
    current = read_mpu_acceleration(address)

    motion = (
        abs(current[0] - previous[0]) +
        abs(current[1] - previous[1]) +
        abs(current[2] - previous[2])
    )

    previous[0] = current[0]
    previous[1] = current[1]
    previous[2] = current[2]

    return motion


def read_leg_motion():
    left_motion = 0.0
    right_motion = 0.0

    if has_mpu:
        left_motion = read_mpu_motion(
            mpu_addr,
            prev_left
        )

    if has_mpu2:
        right_motion = read_mpu_motion(
            mpu2_addr,
            prev_right
        )

    if has_mpu and has_mpu2:
        combined_motion = (
            left_motion + right_motion
        ) / 2.0
    elif has_mpu:
        combined_motion = left_motion
    elif has_mpu2:
        combined_motion = right_motion
    else:
        combined_motion = 0.0

    return combined_motion


# Graph layouts

resp_x, resp_y, resp_w, resp_h = 0, 18, 320, 80
resp_mid_y = resp_y + (resp_h // 2)

gsr_x, gsr_y, gsr_w, gsr_h = 0, 159, 320, 80

hr_x, hr_y, hr_w, hr_h = 0, 18, 320, 80
hr_mid_y = hr_y + (hr_h // 2)

mot_x, mot_y, mot_w, mot_h = 0, 159, 320, 80


# Screen 1

display.clear(black)

display.draw_text8x8(
    4, 5,
    "respiration:",
    white,
    black
)

display.draw_rectangle(
    resp_x, resp_y, resp_w, resp_h, gray
)

display.draw_line(
    1, resp_mid_y,
    resp_w - 2, resp_mid_y,
    dark
)

display.draw_line(
    0, gsr_y - 18,
    319, gsr_y - 18,
    gray
)

display.draw_text8x8(
    4, gsr_y - 13,
    "skin resistance (kOhm):",
    white,
    black
)

display.draw_rectangle(
    gsr_x, gsr_y, gsr_w, gsr_h, gray
)


# Screen 2

display2.clear(black)

display2.draw_text8x8(
    4, 5,
    "heart rate:",
    white,
    black
)

display2.draw_rectangle(
    hr_x, hr_y, hr_w, hr_h, gray
)

for guide_bpm in (60, 100, 140):
    guide_y = (
        hr_y + hr_h - 3 -
        int(
            ((guide_bpm - 40.0) / 140.0) *
            (hr_h - 6)
        )
    )

    display2.draw_line(
        hr_x + 1,
        guide_y,
        hr_x + hr_w - 2,
        guide_y,
        dark
    )

display2.draw_line(
    0, mot_y - 18,
    319, mot_y - 18,
    gray
)

display2.draw_text8x8(
    4, mot_y - 13,
    "leg motion:",
    white,
    black
)

display2.draw_rectangle(
    mot_x, mot_y, mot_w, mot_h, gray
)


# hardware graph scrolling

SCREEN1_SCROLL_STEP = 4
SCREEN2_SCROLL_STEP = 2
GRAPH_RIGHT_X = 318

screen1_scroll_offset = 0
screen2_scroll_offset = 0


def configure_horizontal_scroll(target_display):
    # the panel is rotated 90 degrees, so vertical scrolling moves pixels horizontally
    target_display.write_cmd(
        Display.VSCRDEF,
        0x00, 0x00,
        0x01, 0x40,
        0x00, 0x00
    )
    target_display.write_cmd(Display.VSCRSADD, 0x00, 0x00)


def redraw_screen1_fixed_ui(phase_str, stretch_resistance, gsr_resistance):
    display.fill_rectangle(0, 0, 320, 17, black)
    display.draw_text8x8(4, 5, "respiration:", white, black)
    display.draw_text8x8(
        105, 5,
        f"{phase_str} ({stretch_resistance:6.1f}k) ",
        cyan, black
    )

    display.fill_rectangle(0, gsr_y - 18, 320, 17, black)
    display.draw_line(0, gsr_y - 18, 319, gsr_y - 18, gray)
    display.draw_text8x8(
        4, gsr_y - 13,
        "skin resistance (kOhm):",
        white, black
    )
    display.draw_text8x8(
        190, gsr_y - 13,
        f"{gsr_resistance:6.1f} k ",
        green, black
    )

    display.draw_rectangle(resp_x, resp_y, resp_w, resp_h, gray)
    display.draw_line(
        1, resp_mid_y, resp_w - 2, resp_mid_y, dark
    )
    display.draw_rectangle(gsr_x, gsr_y, gsr_w, gsr_h, gray)


def update_screen1_graphs(
    resp_value, gsr_value, phase_str,
    stretch_resistance, gsr_resistance
):
    global screen1_scroll_offset
    global prev_resp_y, prev_gsr_y

    screen1_scroll_offset = (
        screen1_scroll_offset - SCREEN1_SCROLL_STEP
    ) % 320

    display.write_cmd(
        Display.VSCRSADD,
        (screen1_scroll_offset >> 8) & 0xFF,
        screen1_scroll_offset & 0xFF
    )

    # clear the newly exposed right edge of both graphs
    clear_x = GRAPH_RIGHT_X - SCREEN1_SCROLL_STEP + 1
    display.fill_rectangle(
        clear_x, resp_y + 1,
        SCREEN1_SCROLL_STEP, resp_h - 2,
        black
    )
    display.fill_rectangle(
        clear_x, gsr_y + 1,
        SCREEN1_SCROLL_STEP, gsr_h - 2,
        black
    )

    redraw_screen1_fixed_ui(
        phase_str, stretch_resistance, gsr_resistance
    )

    display.draw_line(
        GRAPH_RIGHT_X - SCREEN1_SCROLL_STEP,
        prev_resp_y,
        GRAPH_RIGHT_X,
        resp_value,
        cyan
    )
    display.draw_line(
        GRAPH_RIGHT_X - SCREEN1_SCROLL_STEP,
        prev_gsr_y,
        GRAPH_RIGHT_X,
        gsr_value,
        green
    )

    prev_resp_y = resp_value
    prev_gsr_y = gsr_value


def redraw_screen2_fixed_ui(motion_g):
    display2.fill_rectangle(0, 0, 320, 17, black)
    display2.draw_text8x8(4, 5, "heart rate:", white, black)

    bpm_text = (
        f"{bpm:3d} bpm "
        if bpm > 0
        else "-- bpm  "
    )
    display2.draw_text8x8(100, 5, bpm_text, red, black)

    display2.fill_rectangle(0, mot_y - 18, 320, 17, black)
    display2.draw_line(
        0, mot_y - 18, 319, mot_y - 18, gray
    )
    display2.draw_text8x8(
        4, mot_y - 13, "leg motion:", white, black
    )
    display2.draw_text8x8(
        100, mot_y - 13, f"{motion_g:4.2f} g ", yellow, black
    )

    display2.draw_rectangle(hr_x, hr_y, hr_w, hr_h, gray)
    for guide_bpm in (60, 100, 140):
        guide_y = heart_rate_graph_y(guide_bpm)
        display2.draw_line(
            hr_x + 1, guide_y,
            hr_x + hr_w - 2, guide_y,
            dark
        )

    display2.draw_rectangle(mot_x, mot_y, mot_w, mot_h, gray)


# configure both lcds for horizontal paper-style scrolling
configure_horizontal_scroll(display)
configure_horizontal_scroll(display2)


# heart-rate graph

HR_GRAPH_X_STEP = SCREEN2_SCROLL_STEP
HR_GRAPH_INTERVAL_MS = 250

HR_GRAPH_MIN_BPM = 40.0
HR_GRAPH_MAX_BPM = 180.0

prev_hr_graph_y = None
prev_mot_graph_y = None
last_hr_graph_ms = time.ticks_ms()


def heart_rate_graph_y(rate):
    rate = clamp(
        float(rate),
        HR_GRAPH_MIN_BPM,
        HR_GRAPH_MAX_BPM
    )

    fraction = (
        (rate - HR_GRAPH_MIN_BPM) /
        (HR_GRAPH_MAX_BPM - HR_GRAPH_MIN_BPM)
    )

    graph_bottom = hr_y + hr_h - 3
    graph_height = hr_h - 6

    return graph_bottom - int(
        fraction * graph_height
    )


# Graph replay logging

def graph_elapsed_us():
    if start_us is None:
        return 0

    return time.ticks_diff(
        time.ticks_us(),
        start_us
    )


def queue_graph_point(
    channel,
    graph_x,
    graph_y,
    value,
    raw_value,
    bpm_value,
    respiration_phase
):
    global replay_buffer_length

    if not logging_enabled:
        return

    elapsed_us = graph_elapsed_us()

    row = (
        str(elapsed_us) + "," +
        str(channel) + "," +
        str(graph_x) + "," +
        str(graph_y) + "," +
        str(value) + "," +
        str(raw_value) + "," +
        str(bpm_value) + "," +
        str(respiration_phase).strip() +
        "\n"
    )

    encoded = row.encode("utf-8")

    if len(encoded) > REPLAY_BUFFER_SIZE:
        log_state(
            "replay_buffer_error",
            "graph row too large",
            "replay buffer error"
        )
        return

    if (
        replay_buffer_length + len(encoded)
        > REPLAY_BUFFER_SIZE
    ):
        write_graph_rows()

    if (
        replay_buffer_length + len(encoded)
        <= REPLAY_BUFFER_SIZE
    ):
        replay_buffer[
            replay_buffer_length:
            replay_buffer_length + len(encoded)
        ] = encoded

        replay_buffer_length += len(encoded)


def write_graph_rows():
    global replay_buffer_length
    global last_replay_write_ms
    global logged_rows
    global logged_bytes
    global logging_enabled
    global log_file

    if not logging_enabled or log_file is None:
        replay_buffer_length = 0
        return

    if replay_buffer_length == 0:
        return

    try:
        deselect_spi_devices()

        spi.init(
            baudrate=10000000,
            polarity=0,
            phase=0
        )

        batch_length = replay_buffer_length
        batch = bytes(replay_buffer[:batch_length])
        result = log_file.write(batch)

        if result is not None and result != batch_length:
            raise OSError("incomplete replay data write")

        logged_bytes += batch_length
        logged_rows += batch.count(b'\n')

        replay_buffer_length = 0
        last_replay_write_ms = time.ticks_ms()

        clear_error_state("sd_write_error")

    except Exception as e:
        log_error_state(
            "sd_write_error",
            e,
            "sd write error"
        )

        logging_enabled = False

        log_state(
            "sd_logging",
            False,
            "sd logging"
        )

        try:
            log_file.close()
        except Exception:
            pass

        log_file = None

    finally:
        spi.init(
            baudrate=40000000,
            polarity=0,
            phase=0
        )
        deselect_spi_devices()


def flush_log():
    global logging_enabled
    global log_file
    global last_flush_ms

    if not logging_enabled or log_file is None:
        return

    write_graph_rows()

    if not logging_enabled or log_file is None:
        return

    try:
        deselect_spi_devices()

        spi.init(
            baudrate=10000000,
            polarity=0,
            phase=0
        )

        log_file.flush()

        os.sync()

        last_flush_ms = time.ticks_ms()

        clear_error_state("sd_flush_error")

    except Exception as e:
        log_error_state(
            "sd_flush_error",
            e,
            "sd flush error"
        )

        logging_enabled = False

        log_state(
            "sd_logging",
            False,
            "sd logging"
        )

        try:
            log_file.close()
        except Exception:
            pass

        log_file = None

    finally:
        spi.init(
            baudrate=40000000,
            polarity=0,
            phase=0
        )
        deselect_spi_devices()


# Shutdown

def shutdown_system():
    global logging_enabled
    global log_file
    global replay_buffer_length
    global sd_mounted
    global max30102_ready

    sd_shutdown_ok = True

    print("")
    print("shutdown requested")
    print("stopping sensor collection")
    print("finishing sd card logging")

    if has_max30102 and max30102_ready:
        try:
            max30102_write(
                MAX30102_REG_MODE_CONFIG,
                0x80
            )
            time.sleep_ms(20)
            print("max30102 collection stopped")
        except Exception as e:
            sd_shutdown_ok = False
            print("max30102 shutdown warning:", e)

    max30102_ready = False

    if has_mpu:
        try:
            i2c.writeto_mem(mpu_addr, 0x6B, b'\x40')
            print("left mpu6050 sleeping")
        except Exception as e:
            print("left mpu6050 shutdown warning:", e)

    if has_mpu2:
        try:
            i2c.writeto_mem(mpu2_addr, 0x6B, b'\x40')
            print("right mpu6050 sleeping")
        except Exception as e:
            print("right mpu6050 shutdown warning:", e)

    if logging_enabled and log_file is not None:
        print("writing remaining replay data")
        write_graph_rows()

        if replay_buffer_length != 0:
            sd_shutdown_ok = False

    if log_file is not None:
        try:
            log_file.flush()
            print("sd file buffer flushed")
        except Exception as e:
            sd_shutdown_ok = False
            print("sd final flush warning:", e)

        try:
            os.sync()
            print("filesystem synced")
        except Exception as e:
            sd_shutdown_ok = False
            print("filesystem sync warning:", e)

        try:
            log_file.close()
            print("replay csv file closed")
        except Exception as e:
            sd_shutdown_ok = False
            print("sd close warning:", e)

        log_file = None

    logging_enabled = False

    if sd_mounted:
        try:
            os.umount("/sd")
            sd_mounted = False
            print("microsd unmounted")
        except Exception as e:
            sd_shutdown_ok = False
            print("microsd unmount warning:", e)

    replay_buffer_length = 0

    spi.init(
        baudrate=40000000,
        polarity=0,
        phase=0
    )

    deselect_spi_devices()

    print("sensor collection stopped")
    print("sd logging stopped")

    if sd_shutdown_ok:
        print("sd card shutdown completed")
    else:
        print("warning: sd card shutdown was not fully verified")

    print("shutdown complete")
    print("")

    return sd_shutdown_ok


# heart-rate and leg-motion graph drawing

def draw_hr_trend_point(motion_y, motion_g):
    global screen2_scroll_offset
    global prev_hr_graph_y, prev_mot_graph_y
    global last_hr_graph_ms

    current_ms = time.ticks_ms()

    if time.ticks_diff(
        current_ms,
        last_hr_graph_ms
    ) < HR_GRAPH_INTERVAL_MS:
        return

    last_hr_graph_ms = current_ms

    screen2_scroll_offset = (
        screen2_scroll_offset - SCREEN2_SCROLL_STEP
    ) % 320

    display2.write_cmd(
        Display.VSCRSADD,
        (screen2_scroll_offset >> 8) & 0xFF,
        screen2_scroll_offset & 0xFF
    )

    # clear the newly exposed right edge of both graphs
    clear_x = GRAPH_RIGHT_X - SCREEN2_SCROLL_STEP + 1
    display2.fill_rectangle(
        clear_x, hr_y + 1,
        SCREEN2_SCROLL_STEP, hr_h - 2,
        black
    )
    display2.fill_rectangle(
        clear_x, mot_y + 1,
        SCREEN2_SCROLL_STEP, mot_h - 2,
        black
    )

    redraw_screen2_fixed_ui(motion_g)

    # draw the newest leg-motion sample at the fixed right edge
    if prev_mot_graph_y is None:
        display2.draw_pixel(
            GRAPH_RIGHT_X, motion_y, yellow
        )
    else:
        display2.draw_line(
            GRAPH_RIGHT_X - SCREEN2_SCROLL_STEP,
            prev_mot_graph_y,
            GRAPH_RIGHT_X,
            motion_y,
            yellow
        )

    prev_mot_graph_y = motion_y

    queue_graph_point(
        "leg_motion",
        GRAPH_RIGHT_X,
        motion_y,
        round(motion_g, 5),
        round(motion_g, 5),
        bpm,
        "none"
    )

    # draw the newest bpm sample on the same time scale
    if bpm > 0:
        current_y = heart_rate_graph_y(bpm)

        if prev_hr_graph_y is not None:
            display2.draw_line(
                GRAPH_RIGHT_X - SCREEN2_SCROLL_STEP,
                prev_hr_graph_y,
                GRAPH_RIGHT_X,
                current_y,
                red
            )
        else:
            display2.draw_pixel(
                GRAPH_RIGHT_X, current_y, red
            )

        queue_graph_point(
            "heart_rate",
            GRAPH_RIGHT_X,
            current_y,
            bpm,
            red_sample_value,
            bpm,
            "none"
        )

        prev_hr_graph_y = current_y
    else:
        prev_hr_graph_y = None


# Main loop setup

prev_resp_y = resp_mid_y
prev_gsr_y = gsr_y + (gsr_h // 2)
prev_mot_y = mot_y + (mot_h // 2)

initial_stretch_raw = read_stretchpad()

stretch_voltage, stretch_resistance = (
    stretch_resistance_from_raw(initial_stretch_raw)
)

stretch_baseline = stretch_resistance
prev_stretch_resistance = stretch_resistance

prev_resp_delta = 0.0

max_motion_g = 1.5

start_ms = time.ticks_ms()
start_us = time.ticks_us()

last_replay_write_ms = time.ticks_ms()
last_flush_ms = time.ticks_ms()
last_hr_graph_ms = time.ticks_ms()

print("")
print("sensor system started")
print("stretchpad: gpio0")
print("stretchpad calibrated voltage:", stretch_has_calibrated_voltage)
print("stretchpad startup resistance:", round(stretch_resistance, 2), "kohm")
print("gsr: spi cs gpio10")
print("mpu6050 left:", has_mpu)
print("mpu6050 right:", has_mpu2)
print("max30102 ready:", max30102_ready)
print("microSD logging:", logging_enabled)
print("replay buffer:", REPLAY_BUFFER_SIZE, "bytes")
print("heart-rate graph: bpm trend")
print("heart-rate graph interval:", HR_GRAPH_INTERVAL_MS, "ms")
print("heart-rate graph window: 40 seconds")
print("shutdown button: RX / GPIO20, hold for 3 seconds")
print("graph displays: 320 x 240")
print("")


# Main loop

while True:

    if check_shutdown_button():
        shutdown_requested = True
        break

    now_ms = time.ticks_ms()
    elapsed_ms = time.ticks_diff(now_ms, start_ms)

    stretch_raw = read_stretchpad()

    stretch_voltage, stretch_resistance = (
        stretch_resistance_from_raw(stretch_raw)
    )

    stretch_delta = (
        stretch_resistance - stretch_baseline
    )

    resistance_slope = (
        stretch_resistance - prev_stretch_resistance
    )

    prev_stretch_resistance = stretch_resistance

    normalized_resistance = (
        (stretch_resistance - STRETCH_RESISTANCE_MIN) /
        (STRETCH_RESISTANCE_MAX - STRETCH_RESISTANCE_MIN)
    )

    normalized_resistance = clamp(
        normalized_resistance,
        0.0,
        1.0
    )

    raw_resp_y = (
        resp_y + resp_h - 2 -
        int(normalized_resistance * (resp_h - 4))
    )

    resp_y_value = clamp(
        raw_resp_y,
        resp_y + 2,
        resp_y + resp_h - 3
    )

    if abs(resistance_slope) < 0.15:
        phase_str = "hold   "
    elif resistance_slope > 0.15:
        phase_str = "inhale "
    else:
        phase_str = "exhale "

    gsr_adc = read_gsr()

    gsr_voltage = gsr_voltage_from_adc(gsr_adc)

    gsr_resistance = gsr_resistance_from_voltage(
        gsr_voltage
    )

    gsr_y_value = clamp(
        gsr_graph_position(gsr_resistance),
        gsr_y + 2,
        gsr_y + gsr_h - 3
    )

    if has_max30102:
        new_samples = read_max30102_samples()

        for sample in new_samples:
            process_max30102_sample(sample)

    else:
        red_sample_value = 0
        red_ac = 0.0
        red_ac_filtered = 0.0
        red_ac_peak = 100.0
        bpm = 0

    motion_g = read_leg_motion()

    raw_mot_y = (
        mot_y +
        (mot_h // 2) -
        int(
            (motion_g / max_motion_g) *
            ((mot_h // 2) - 3)
        )
    )

    mot_y_value = clamp(
        raw_mot_y,
        mot_y + 2,
        mot_y + mot_h - 3
    )

    update_screen1_graphs(
        resp_y_value,
        gsr_y_value,
        phase_str,
        stretch_resistance,
        gsr_resistance
    )

    queue_graph_point(
        "respiration",
        GRAPH_RIGHT_X,
        resp_y_value,
        round(stretch_resistance, 3),
        stretch_raw,
        bpm,
        phase_str
    )

    queue_graph_point(
        "gsr",
        GRAPH_RIGHT_X,
        gsr_y_value,
        round(gsr_resistance, 3),
        gsr_adc,
        bpm,
        phase_str
    )

    draw_hr_trend_point(mot_y_value, motion_g)

    current_ms = time.ticks_ms()

    if logging_enabled:
        if (
            replay_buffer_length >= REPLAY_BUFFER_SIZE
            or time.ticks_diff(
                current_ms,
                last_replay_write_ms
            ) >= REPLAY_WRITE_INTERVAL_MS
        ):
            write_graph_rows()

    current_ms = time.ticks_ms()

    if logging_enabled:
        if time.ticks_diff(
            current_ms,
            last_flush_ms
        ) >= REPLAY_FLUSH_INTERVAL_MS:
            flush_log()

    time.sleep_ms(15)


# Shutdown screens

if shutdown_requested:
    sd_shutdown_ok = shutdown_system()

    display.write_cmd(Display.VSCRSADD, 0x00, 0x00)
    display2.write_cmd(Display.VSCRSADD, 0x00, 0x00)

    display.clear(black)
    display2.clear(black)

    line1 = "YOU CAN SAFELY"
    line2 = "UNPLUG DEVICE :)"

    line1_width = len(line1) * 8 * 2
    line2_width = len(line2) * 8 * 2

    line1_x = (320 - line1_width) // 2
    line2_x = (320 - line2_width) // 2

    draw_large_text(
        display,
        line1,
        line1_x,
        88,
        green,
        black,
        2
    )

    draw_large_text(
        display,
        line2,
        line2_x,
        128,
        green,
        black,
        2
    )

    draw_heptagon_logo(display2)

    print("heptagon logo displayed on lcd2")

    if sd_shutdown_ok:
        print("you can safely unplug device")
    else:
        print("warning: sd shutdown was not fully verified")
        print("check serial output before removing power")

    while True:
        time.sleep_ms(1000)
