#include "wokwi-api.h"
#include <math.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#define FIFO_SIZE 32
#define FIFO_MASK 31

typedef struct {
  uint8_t regs[256];
  uint8_t reg_addr;
  bool expect_reg_addr;
  uint8_t fifo_byte_idx;
  uint8_t fifo_channel_idx;
  uint8_t fifo_wr;
  uint8_t fifo_rd;
  uint8_t fifo_count;
  uint8_t overflow_count;
  uint32_t ir_fifo[FIFO_SIZE];
  uint32_t red_fifo[FIFO_SIZE];
  float phase;
  float bpm_attr;
  uint32_t bpm_handle;
  timer_t sample_timer;
} chip_state_t;

static const uint16_t sample_rates[8] = {
  50, 100, 200, 400, 800, 1000, 1600, 3200
};

static uint16_t configured_sample_rate(chip_state_t *chip) {
  uint8_t code = (chip->regs[0x0A] >> 2) & 0x07;
  return sample_rates[code];
}

static void reset_registers(chip_state_t *chip) {
  memset(chip->regs, 0, sizeof(chip->regs));
  chip->regs[0x08] = 0x10; /* FIFO rollover enabled */
  chip->regs[0x09] = 0x02; /* heart-rate mode: IR channel */
  chip->regs[0x0A] = 0x27; /* 100 samples/s, 411 us pulse width */
  chip->regs[0x0C] = 0x24; /* red LED current */
  chip->regs[0x0D] = 0x24; /* IR LED current */
  chip->regs[0xFE] = 0x00; /* revision ID */
  chip->regs[0xFF] = 0x15; /* MAX30102 part ID */
  chip->fifo_wr = 0;
  chip->fifo_rd = 0;
  chip->fifo_count = 0;
  chip->overflow_count = 0;
  chip->fifo_byte_idx = 0;
  chip->fifo_channel_idx = 0;
  chip->phase = 0.0f;
}

static void update_interrupt_status(chip_state_t *chip) {
  /* Data-ready status bit is set when at least one FIFO sample is present. */
  if (chip->fifo_count > 0) chip->regs[0x00] |= 0x40;
  else chip->regs[0x00] &= (uint8_t)~0x40;
}

static uint32_t make_ppg_sample(float phase, float amplitude, float baseline) {
  float systolic = expf(-powf((phase - 0.12f) / 0.035f, 2.0f)) * amplitude;
  float reflected = expf(-powf((phase - 0.31f) / 0.075f, 2.0f)) * (amplitude * 0.20f);
  float value = baseline + systolic + reflected;
  if (value < 0.0f) value = 0.0f;
  if (value > 262143.0f) value = 262143.0f;
  return (uint32_t)value & 0x3FFFF;
}

static void push_sample(chip_state_t *chip) {
  float bpm = attr_read_float(chip->bpm_handle);
  if (bpm < 1.0f) bpm = 75.0f;
  if (bpm > 240.0f) bpm = 240.0f;

  uint16_t rate = configured_sample_rate(chip);
  chip->phase += bpm / (60.0f * (float)rate);
  while (chip->phase >= 1.0f) chip->phase -= 1.0f;

  /* Separate red and IR PPG channels, with the same beat timing. */
  uint32_t ir = make_ppg_sample(chip->phase, 24000.0f, 52000.0f);
  uint32_t red = make_ppg_sample(chip->phase, 15000.0f, 43000.0f);

  if (chip->fifo_count == FIFO_SIZE) {
    if (chip->regs[0x08] & 0x10) {
      chip->fifo_rd = (chip->fifo_rd + 1) & FIFO_MASK;
      chip->fifo_count--;
    } else {
      chip->overflow_count = (chip->overflow_count + 1) & 0x1F;
      chip->regs[0x05] = chip->overflow_count;
      return;
    }
    chip->overflow_count = (chip->overflow_count + 1) & 0x1F;
    chip->regs[0x05] = chip->overflow_count;
  }

  chip->ir_fifo[chip->fifo_wr] = ir;
  chip->red_fifo[chip->fifo_wr] = red;
  chip->fifo_wr = (chip->fifo_wr + 1) & FIFO_MASK;
  chip->fifo_count++;
  chip->regs[0x04] = chip->fifo_wr;
  update_interrupt_status(chip);
}

static void chip_timer_callback(void *user_data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  push_sample(chip);
}

static uint8_t fifo_read_byte(chip_state_t *chip) {
  if (chip->fifo_count == 0) return 0;

  uint8_t mode = chip->regs[0x09] & 0x07;
  uint32_t value;

  /* In SpO2 mode the FIFO stores RED then IR. Heart-rate mode stores IR. */
  if (mode == 3 && chip->fifo_channel_idx == 0) {
    value = chip->red_fifo[chip->fifo_rd];
  } else {
    value = chip->ir_fifo[chip->fifo_rd];
  }

  uint8_t result;
  if (chip->fifo_byte_idx == 0) result = (value >> 16) & 0x03;
  else if (chip->fifo_byte_idx == 1) result = (value >> 8) & 0xFF;
  else result = value & 0xFF;

  chip->fifo_byte_idx++;
  if (chip->fifo_byte_idx >= 3) {
    chip->fifo_byte_idx = 0;
    if (mode == 3 && chip->fifo_channel_idx == 0) {
      chip->fifo_channel_idx = 1;
    } else {
      chip->fifo_channel_idx = 0;
      chip->fifo_rd = (chip->fifo_rd + 1) & FIFO_MASK;
      if (chip->fifo_count > 0) chip->fifo_count--;
      chip->regs[0x06] = chip->fifo_rd;
      update_interrupt_status(chip);
    }
  }
  return result;
}

static uint8_t read_register(chip_state_t *chip, uint8_t address) {
  switch (address) {
    case 0x00:
    case 0x01: {
      uint8_t value = chip->regs[address];
      chip->regs[address] = 0; /* interrupt status clears when read */
      return value;
    }
    case 0x04: return chip->fifo_wr;
    case 0x05: return chip->overflow_count;
    case 0x06: return chip->fifo_rd;
    case 0x07: return fifo_read_byte(chip);
    case 0xFE: return 0x00;
    case 0xFF: return 0x15;
    default: return chip->regs[address];
  }
}

static void write_register(chip_state_t *chip, uint8_t address, uint8_t value) {
  switch (address) {
    case 0x04:
      chip->fifo_wr = value & FIFO_MASK;
      chip->regs[0x04] = chip->fifo_wr;
      chip->fifo_count = 0;
      break;
    case 0x05:
      chip->overflow_count = value & 0x1F;
      chip->regs[0x05] = chip->overflow_count;
      break;
    case 0x06:
      chip->fifo_rd = value & FIFO_MASK;
      chip->regs[0x06] = chip->fifo_rd;
      chip->fifo_count = 0;
      break;
    case 0x08:
      chip->regs[0x08] = value;
      break;
    case 0x09:
      if (value & 0x40) {
        reset_registers(chip);
        chip->regs[0x09] &= (uint8_t)~0x40;
      } else {
        chip->regs[0x09] = value & 0x7F;
      }
      break;
    case 0x0A:
      chip->regs[0x0A] = value;
      timer_start(chip->sample_timer,
                  1000000U / configured_sample_rate(chip), true);
      break;
    case 0x00:
    case 0x01:
    case 0xFF:
    case 0xFE:
      break; /* read-only status and identity registers */
    default:
      chip->regs[address] = value;
      break;
  }
}

static bool on_i2c_connect(void *user_data, uint32_t address, bool connected) {
  chip_state_t *chip = (chip_state_t *)user_data;
  if (connected) {
    chip->expect_reg_addr = true;
  }
  return true;
}

static uint8_t on_i2c_read(void *user_data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  uint8_t value = read_register(chip, chip->reg_addr);

  /* FIFO_DATA is a fixed address. Other registers auto-increment. */
  if (chip->reg_addr != 0x07) chip->reg_addr++;
  return value;
}

static bool on_i2c_write(void *user_data, uint8_t data) {
  chip_state_t *chip = (chip_state_t *)user_data;

  if (chip->expect_reg_addr) {
    chip->reg_addr = data;
    chip->expect_reg_addr = false;
  } else {
    write_register(chip, chip->reg_addr, data);
    if (chip->reg_addr != 0x07) chip->reg_addr++;
  }
  return true;
}

void chip_init(void) {
  chip_state_t *chip = calloc(1, sizeof(chip_state_t));
  if (!chip) return;

  chip->bpm_handle = attr_init_float("bpm", 75.0f);
  reset_registers(chip);

  const i2c_config_t i2c = {
    .address = 0x57,
    .scl = pin_init("SCL", INPUT),
    .sda = pin_init("SDA", INPUT),
    .connect = on_i2c_connect,
    .read = on_i2c_read,
    .write = on_i2c_write,
    .user_data = chip,
  };
  i2c_init(&i2c);

  const timer_config_t timer_config = {
    .callback = chip_timer_callback,
    .user_data = chip,
  };
  chip->sample_timer = timer_init(&timer_config);
  timer_start(chip->sample_timer,
              1000000U / configured_sample_rate(chip), true);
}

