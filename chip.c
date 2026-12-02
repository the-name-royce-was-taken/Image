
#include "wokwi-api.h"
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <math.h>

/* max30102 register addresses */

#define REG_INT_STATUS_1       0x00
#define REG_INT_STATUS_2       0x01
#define REG_INT_ENABLE_1       0x02
#define REG_INT_ENABLE_2       0x03

#define REG_FIFO_WR_PTR        0x04
#define REG_OVF_COUNTER        0x05
#define REG_FIFO_RD_PTR        0x06
#define REG_FIFO_DATA          0x07

#define REG_FIFO_CONFIG        0x08
#define REG_MODE_CONFIG        0x09
#define REG_SPO2_CONFIG        0x0A

#define REG_LED1_PA            0x0C
#define REG_LED2_PA            0x0D

#define REG_MULTI_CONFIG_1     0x11
#define REG_MULTI_CONFIG_2     0x12

#define REG_TEMP_INTEGER       0x1F
#define REG_TEMP_FRACTION      0x20
#define REG_TEMP_CONFIG        0x21

#define REG_REVISION_ID        0xFE
#define REG_PART_ID            0xFF

/* sensor settings */

#define MAX30102_ADDRESS       0x57

#define FIFO_SIZE              32
#define FIFO_MASK              0x1F

#define ADC_MAX                0x3FFFF

#define TIMER_INTERVAL_US      100

#define STATUS_A_FULL          0x80
#define STATUS_PPG_READY       0x40
#define STATUS_ALC_OVERFLOW    0x20

#define MODE_HEART_RATE        0x02
#define MODE_SPO2              0x03
#define MODE_MULTI_LED         0x07

typedef struct {
    uint32_t red;
    uint32_t ir;
} fifo_sample_t;

typedef struct {
    uint8_t registers[256];

    uint8_t reg_addr;
    bool expecting_register;

    fifo_sample_t fifo[FIFO_SIZE];

    uint8_t fifo_wr_ptr;
    uint8_t fifo_rd_ptr;
    uint8_t fifo_count;
    uint8_t fifo_byte_index;

    uint8_t overflow_counter;

    uint32_t bpm_attr;
    uint32_t log_counter;

    timer_t timer;

    uint64_t last_update_ns;
    uint64_t sample_accumulator_ns;

    double heartbeat_phase;

    bool initialized;
} chip_state_t;


/* forward declarations */

static void reset_sensor(chip_state_t *chip);
static void update_fifo_registers(chip_state_t *chip);
static void fifo_push(chip_state_t *chip, uint32_t red, uint32_t ir);


/* ---------------------------------------------------------
   fifo management
   --------------------------------------------------------- */

static void update_fifo_registers(chip_state_t *chip) {
    chip->registers[REG_FIFO_WR_PTR] =
        chip->fifo_wr_ptr & FIFO_MASK;

    chip->registers[REG_FIFO_RD_PTR] =
        chip->fifo_rd_ptr & FIFO_MASK;

    chip->registers[REG_OVF_COUNTER] =
        chip->overflow_counter & FIFO_MASK;
}

static void clear_fifo(chip_state_t *chip) {
    chip->fifo_wr_ptr = 0;
    chip->fifo_rd_ptr = 0;
    chip->fifo_count = 0;
    chip->fifo_byte_index = 0;
    chip->overflow_counter = 0;

    chip->registers[REG_INT_STATUS_1] = 0;

    update_fifo_registers(chip);
}

static void update_fifo_status(chip_state_t *chip) {
    uint8_t threshold =
        chip->registers[REG_FIFO_CONFIG] & 0x0F;

    uint8_t empty_slots =
        FIFO_SIZE - chip->fifo_count;

    if (empty_slots <= threshold) {
        chip->registers[REG_INT_STATUS_1] |=
            STATUS_A_FULL;
    }
}

static void fifo_push(
    chip_state_t *chip,
    uint32_t red,
    uint32_t ir
) {
    bool rollover_enabled =
        (chip->registers[REG_FIFO_CONFIG] & 0x10) != 0;

    if (chip->fifo_count >= FIFO_SIZE) {
        if (!rollover_enabled) {
            if (chip->overflow_counter < FIFO_MASK) {
                chip->overflow_counter++;
            }

            chip->registers[REG_INT_STATUS_1] |=
                STATUS_ALC_OVERFLOW;

            update_fifo_registers(chip);
            return;
        }

        /*
           with rollover enabled, discard the oldest
           unread sample before storing the new one
        */

        chip->fifo_rd_ptr =
            (chip->fifo_rd_ptr + 1) & FIFO_MASK;

        chip->fifo_count--;

        chip->fifo_byte_index = 0;
    }

    chip->fifo[chip->fifo_wr_ptr].red =
        red & ADC_MAX;

    chip->fifo[chip->fifo_wr_ptr].ir =
        ir & ADC_MAX;

    chip->fifo_wr_ptr =
        (chip->fifo_wr_ptr + 1) & FIFO_MASK;

    chip->fifo_count++;

    chip->registers[REG_INT_STATUS_1] |=
        STATUS_PPG_READY;

    update_fifo_registers(chip);
    update_fifo_status(chip);
}


/* ---------------------------------------------------------
   sensor reset
   --------------------------------------------------------- */

static void reset_sensor(chip_state_t *chip) {
    for (int i = 0; i < 256; i++) {
        chip->registers[i] = 0;
    }

    chip->registers[REG_MODE_CONFIG] = 0x00;
    chip->registers[REG_FIFO_CONFIG] = 0x00;
    chip->registers[REG_SPO2_CONFIG] = 0x00;

    chip->registers[REG_REVISION_ID] = 0x03;
    chip->registers[REG_PART_ID] = 0x15;

    chip->registers[REG_TEMP_INTEGER] = 23;
    chip->registers[REG_TEMP_FRACTION] = 0x00;

    clear_fifo(chip);

    chip->heartbeat_phase = 0.0;
    chip->sample_accumulator_ns = 0;

    chip->last_update_ns = get_sim_nanos();

    chip->initialized = true;
}


/* ---------------------------------------------------------
   sensor configuration
   --------------------------------------------------------- */

static uint16_t get_sample_rate(chip_state_t *chip) {
    static const uint16_t rates[8] = {
        50,
        100,
        200,
        400,
        800,
        1000,
        1600,
        3200
    };

    uint8_t index =
        (chip->registers[REG_SPO2_CONFIG] >> 2) & 0x07;

    return rates[index];
}

static uint8_t get_mode(chip_state_t *chip) {
    return chip->registers[REG_MODE_CONFIG] & 0x07;
}

static bool sensor_is_shutdown(chip_state_t *chip) {
    return (chip->registers[REG_MODE_CONFIG] & 0x80) != 0;
}

static uint8_t get_active_channels(chip_state_t *chip) {
    if (sensor_is_shutdown(chip)) {
        return 0;
    }

    uint8_t mode = get_mode(chip);

    if (mode == MODE_HEART_RATE) {
        return 1;
    }

    if (mode == MODE_SPO2) {
        return 2;
    }

    /*
       multi-led mode requires slot configuration.
       it is not simulated by this model.
    */

    return 0;
}

static uint8_t get_fifo_sample_size(chip_state_t *chip) {
    return get_active_channels(chip) * 3;
}


/* ---------------------------------------------------------
   optical pulse waveform
   --------------------------------------------------------- */

static double gaussian(
    double x,
    double center,
    double width
) {
    double distance = (x - center) / width;

    return exp(-0.5 * distance * distance);
}

static double smoothstep(double x) {
    if (x < 0.0) {
        x = 0.0;
    }

    if (x > 1.0) {
        x = 1.0;
    }

    return x * x * (3.0 - 2.0 * x);
}

static double ppg_waveform(double phase) {
    /*
       deterministic simulated PPG pulse:
       - one large systolic peak
       - a smaller secondary diastolic peak
       - a visible trough between the two peaks
       - fixed amplitude on every heartbeat

       this is a display/test waveform, not a model of
       an individual person's changing blood-flow signal
    */

    const double systolic_amplitude = 6500.0;
    const double secondary_amplitude = 1850.0;

    const double systolic_peak =
        gaussian(phase, 0.18, 0.045);

    const double secondary_peak =
        gaussian(phase, 0.42, 0.060);

    double wave =
        (systolic_amplitude * systolic_peak) +
        (secondary_amplitude * secondary_peak);

    if (wave < 0.0) {
        wave = 0.0;
    }

    return wave;
}


/* ---------------------------------------------------------
   optical adc model
   --------------------------------------------------------- */

static uint32_t make_adc_value(
    double baseline,
    double pulse,
    double led_current
) {
    double value =
        baseline + pulse * led_current;

    if (value < 0.0) {
        value = 0.0;
    }

    if (value > ADC_MAX) {
        value = ADC_MAX;
    }

    return (uint32_t)value;
}

static void generate_sample(chip_state_t *chip) {
    double bpm =
        attr_read_float(chip->bpm_attr);

    if (bpm < 1.0) {
        bpm = 75.0;
    }

    if (bpm > 240.0) {
        bpm = 240.0;
    }

    double wave =
        ppg_waveform(chip->heartbeat_phase);

    /*
       LED1 is RED.
       LED2 is IR.

       the current register controls the simulated
       optical signal amplitude
    */

    double red_current =
        chip->registers[REG_LED1_PA] / 0x24;

    double ir_current =
        chip->registers[REG_LED2_PA] / 0x24;

    if (red_current > 4.0) {
        red_current = 4.0;
    }

    if (ir_current > 4.0) {
        ir_current = 4.0;
    }

    uint32_t red = make_adc_value(
        42000.0,
        wave * 0.72,
        red_current
    );

    uint32_t ir = make_adc_value(
        50000.0,
        wave,
        ir_current
    );

    /* log every 100 generated samples to the Wokwi Chips Console */
    chip->log_counter++;
    if (chip->log_counter >= 10) {
        chip->log_counter = 0;
        printf(
            "MAX30102 | BPM: %.1f | phase: %.4f | wave: %.1f | RED: %lu | IR: %lu | FIFO: %u\n",
            bpm,
            chip->heartbeat_phase,
            wave,
            (unsigned long)red,
            (unsigned long)ir,
            chip->fifo_count
        );
    }

    fifo_push(chip, red, ir);
}


/* ---------------------------------------------------------
   fifo data reading
   --------------------------------------------------------- */

static uint8_t fifo_read_byte(chip_state_t *chip) {
    if (chip->fifo_count == 0) {
        return 0;
    }

    uint8_t sample_size =
        get_fifo_sample_size(chip);

    if (sample_size == 0) {
        return 0;
    }

    fifo_sample_t *sample =
        &chip->fifo[chip->fifo_rd_ptr];

    uint32_t value;

    if (sample_size == 3) {
        value = sample->red;
    }

    else {
        if (chip->fifo_byte_index < 3) {
            value = sample->red;
        } else {
            value = sample->ir;
        }
    }

    uint8_t byte_position =
        chip->fifo_byte_index % 3;

    uint8_t result;

    /*
       18-bit samples are left-justified in
       three bytes, with the upper six bits unused
    */

    if (byte_position == 0) {
        result = (value >> 16) & 0x03;
    }

    else if (byte_position == 1) {
        result = (value >> 8) & 0xFF;
    }

    else {
        result = value & 0xFF;
    }

    chip->fifo_byte_index++;

    /*
       advance the read pointer only after a complete
       sample has been read
    */

    if (chip->fifo_byte_index >= sample_size) {
        chip->fifo_byte_index = 0;

        chip->fifo_rd_ptr =
            (chip->fifo_rd_ptr + 1) & FIFO_MASK;

        if (chip->fifo_count > 0) {
            chip->fifo_count--;
        }

        /*
           the real device clears the overflow counter
           when a complete sample is popped
        */

        chip->overflow_counter = 0;

        update_fifo_registers(chip);

        /*
           reading FIFO data clears PPG ready
        */

        chip->registers[REG_INT_STATUS_1] &=
            ~STATUS_PPG_READY;
    }

    return result;
}


/* ---------------------------------------------------------
   independent sampling timer
   --------------------------------------------------------- */

static void chip_timer_event(void *user_data) {
    chip_state_t *chip =
        (chip_state_t *)user_data;

    if (chip == NULL) {
        return;
    }

    uint64_t now = get_sim_nanos();

    if (!chip->initialized) {
        chip->last_update_ns = now;
        chip->initialized = true;
        return;
    }

    uint64_t elapsed_ns =
        now - chip->last_update_ns;

    chip->last_update_ns = now;

    double bpm =
        attr_read_float(chip->bpm_attr);

    if (bpm < 1.0) {
        bpm = 75.0;
    }

    if (bpm > 240.0) {
        bpm = 240.0;
    }

    /*
       heartbeat timing follows simulation time,
       not the rate of I2C reads
    */

    double elapsed_seconds =
        (double)elapsed_ns / 1000000000.0;

    chip->heartbeat_phase +=
        (bpm / 60.0) * elapsed_seconds;

    while (chip->heartbeat_phase >= 1.0) {
        chip->heartbeat_phase -= 1.0;
    }

    if (get_active_channels(chip) == 0) {
        chip->sample_accumulator_ns = 0;
        return;
    }

    uint16_t sample_rate =
        get_sample_rate(chip);

    uint64_t sample_period_ns =
        1000000000ULL / sample_rate;

    chip->sample_accumulator_ns += elapsed_ns;

    while (
        chip->sample_accumulator_ns >=
        sample_period_ns
    ) {
        chip->sample_accumulator_ns -=
            sample_period_ns;

        generate_sample(chip);
    }
}


/* ---------------------------------------------------------
   register reads
   --------------------------------------------------------- */

static uint8_t read_register(chip_state_t *chip) {
    uint8_t address = chip->reg_addr;

    /*
       FIFO_DATA does not increment the register
       address during burst reads
    */

    if (address == REG_FIFO_DATA) {
        return fifo_read_byte(chip);
    }

    uint8_t result =
        chip->registers[address];

    /*
       interrupt status registers clear on read
    */

    if (
        address == REG_INT_STATUS_1 ||
        address == REG_INT_STATUS_2
    ) {
        chip->registers[address] = 0;
    }

    /*
       reading beyond part ID does not wrap to 0x00
    */

    if (address != REG_PART_ID) {
        chip->reg_addr++;
    }

    return result;
}


/* ---------------------------------------------------------
   register writes
   --------------------------------------------------------- */

static void write_register(
    chip_state_t *chip,
    uint8_t address,
    uint8_t value
) {
    /*
       read-only registers
    */

    if (
        address == REG_PART_ID ||
        address == REG_REVISION_ID ||
        address == REG_INT_STATUS_1 ||
        address == REG_INT_STATUS_2 ||
        address == REG_FIFO_DATA
    ) {
        return;
    }

    /*
       mode configuration:
       bit 6 = software reset
       bit 7 = shutdown
    */

    if (address == REG_MODE_CONFIG) {
        if (value & 0x40) {
            reset_sensor(chip);
            return;
        }

        uint8_t old_mode =
            chip->registers[REG_MODE_CONFIG] & 0x07;

        uint8_t new_mode = value & 0x07;

        chip->registers[REG_MODE_CONFIG] =
            value & 0x87;

        chip->sample_accumulator_ns = 0;
        chip->last_update_ns = get_sim_nanos();

        /*
           clear queued samples when switching between
           different operating modes
        */

        if (old_mode != new_mode) {
            clear_fifo(chip);
        }

        return;
    }

    /*
       fifo write pointer
    */

    if (address == REG_FIFO_WR_PTR) {
        chip->fifo_wr_ptr =
            value & FIFO_MASK;

        chip->fifo_count =
            (chip->fifo_wr_ptr -
             chip->fifo_rd_ptr) & FIFO_MASK;

        chip->fifo_byte_index = 0;

        update_fifo_registers(chip);
        return;
    }

    /*
       fifo overflow counter
    */

    if (address == REG_OVF_COUNTER) {
        chip->overflow_counter =
            value & FIFO_MASK;

        update_fifo_registers(chip);
        return;
    }

    /*
       fifo read pointer
    */

    if (address == REG_FIFO_RD_PTR) {
        chip->fifo_rd_ptr =
            value & FIFO_MASK;

        chip->fifo_count =
            (chip->fifo_wr_ptr -
             chip->fifo_rd_ptr) & FIFO_MASK;

        chip->fifo_byte_index = 0;

        update_fifo_registers(chip);
        return;
    }

    chip->registers[address] = value;
}


/* ---------------------------------------------------------
   i2c callbacks
   --------------------------------------------------------- */

static bool on_i2c_connect(
    void *user_data,
    uint32_t address,
    bool read
) {
    chip_state_t *chip =
        (chip_state_t *)user_data;

    if (chip == NULL) {
        return false;
    }

    /*
       a write transaction begins by selecting
       a register address

       repeated-start reads retain the selected
       register address
    */

    if (!read) {
        chip->expecting_register = true;
    }

    return address == MAX30102_ADDRESS;
}

static uint8_t on_i2c_read(void *user_data) {
    chip_state_t *chip =
        (chip_state_t *)user_data;

    if (chip == NULL) {
        return 0;
    }

    return read_register(chip);
}

static bool on_i2c_write(
    void *user_data,
    uint8_t data
) {
    chip_state_t *chip =
        (chip_state_t *)user_data;

    if (chip == NULL) {
        return false;
    }

    /*
       first byte selects the register
    */

    if (chip->expecting_register) {
        chip->reg_addr = data;
        chip->expecting_register = false;

        if (data == REG_FIFO_DATA) {
            chip->fifo_byte_index = 0;
        }

        return true;
    }

    uint8_t address =
        chip->reg_addr;

    write_register(
        chip,
        address,
        data
    );

    /*
       normal registers auto-increment
       FIFO_DATA and PART_ID do not
    */

    if (
        address != REG_FIFO_DATA &&
        address != REG_PART_ID
    ) {
        chip->reg_addr++;
    }

    return true;
}


/* ---------------------------------------------------------
   chip initialization
   --------------------------------------------------------- */

void chip_init(void) {
    chip_state_t *chip =
        calloc(1, sizeof(chip_state_t));

    if (chip == NULL) {
        printf("MAX30102: memory allocation failed\n");
        return;
    }

    chip->bpm_attr =
        attr_init_float("bpm", 75.0f);

    reset_sensor(chip);

    const i2c_config_t i2c_config = {
        .address = MAX30102_ADDRESS,

        .scl = pin_init("SCL", INPUT),
        .sda = pin_init("SDA", INPUT),

        .connect = on_i2c_connect,
        .read = on_i2c_read,
        .write = on_i2c_write,

        .user_data = chip,
    };

    i2c_init(&i2c_config);

    const timer_config_t timer_config = {
        .callback = chip_timer_event,
        .user_data = chip,
    };

    chip->timer =
        timer_init(&timer_config);

    /*
       the timer generates sensor samples independently
       of i2c reads

       100 microseconds supports the configured
       sample rates up to 3200 samples per second
    */

    timer_start(
        chip->timer,
        TIMER_INTERVAL_US,
        true
    );

    printf("MAX30102 initialized\n");
    printf("I2C address: 0x57\n");
    printf("Part ID: 0x15\n");
    printf("FIFO depth: 32 samples\n");
}
