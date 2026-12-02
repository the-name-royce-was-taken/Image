"""
micropython driver for sd cards using spi bus.
"""

from micropython import const
import time


_CMD_TIMEOUT = const(100)

_R1_IDLE_STATE = const(1 << 0)
_R1_ILLEGAL_COMMAND = const(1 << 2)

_TOKEN_CMD25 = const(0xFC)
_TOKEN_STOP_TRAN = const(0xFD)
_TOKEN_DATA = const(0xFE)


def _crc7(buf, n):
    crc = 0

    for i in range(n):
        crc ^= buf[i]

        for j in range(8):
            crc = ((crc << 1) ^ (0x12 * (crc >> 7))) & 0xFF

    return crc


class SDCard:

    def __init__(self, spi, cs, baudrate=1320000):
        self.spi = spi
        self.cs = cs

        self.cmdbuf = bytearray(6)
        self.dummybuf = bytearray(512)
        self.tokenbuf = bytearray(1)

        for i in range(512):
            self.dummybuf[i] = 0xFF

        self.dummybuf_memoryview = memoryview(self.dummybuf)

        self.init_card(baudrate)

    def init_spi(self, baudrate):
        self.spi.init(
            baudrate=baudrate,
            phase=0,
            polarity=0
        )

    def init_card(self, baudrate):

        print("sd: initializing chip select")

        self.cs.init(self.cs.OUT, value=1)

        print("sd: setting slow spi speed")

        self.init_spi(100000)

        # clock card at least 100 cycles with cs high

        for i in range(16):
            self.spi.write(b"\xff")

        print("sd: sending cmd0")

        # CMD0: initialize card

        for _ in range(5):
            if self.cmd(0, 0) == _R1_IDLE_STATE:
                break
        else:
            raise OSError("no SD card")

        print("sd: card entered idle state")

        # CMD8: determine card version

        print("sd: checking card version")

        r = self.cmd(8, 0x01AA, 4)

        print("sd: cmd8 response:", r)

        if r == _R1_IDLE_STATE:

            print("sd: version 2 card detected")

            self.init_card_v2()

        elif r == (_R1_IDLE_STATE | _R1_ILLEGAL_COMMAND):

            print("sd: version 1 card detected")

            self.init_card_v1()

        else:

            raise OSError(
                "couldn't determine SD card version: " + str(r)
            )

        # get number of sectors

        print("sd: reading card capacity")

        if self.cmd(9, 0, 0, False) != 0:
            raise OSError("no response from SD card")

        csd = bytearray(16)

        self.readinto(csd, True)

        if csd[0] & 0xC0 == 0x40:

            # CSD version 2.0

            self.sectors = (
                (
                    csd[7] << 16 |
                    csd[8] << 8 |
                    csd[9]
                ) + 1
            ) * 1024

        elif csd[0] & 0xC0 == 0x00:

            # CSD version 1.0

            c_size = (
                (csd[6] & 0b11) << 10 |
                csd[7] << 2 |
                csd[8] >> 6
            )

            c_size_mult = (
                (csd[9] & 0b11) << 1 |
                csd[10] >> 7
            )

            read_bl_len = csd[5] & 0b1111

            capacity = (
                (c_size + 1) *
                (2 ** (c_size_mult + 2)) *
                (2 ** read_bl_len)
            )

            self.sectors = capacity // 512

        else:

            raise OSError("SD card CSD format not supported")

        print("sd: sectors:", self.sectors)

        # CMD16 is only required for SDSC cards.
        # SDHC and SDXC cards always use 512-byte blocks.

        if self.cdv == 512:

            print("sd: setting SDSC block size")

            if self.cmd(16, 512) != 0:
                raise OSError("can't set 512 block size")

        else:

            print("sd: SDHC/SDXC block addressing")
            print("sd: skipping cmd16")

        # set high data rate after initialization

        print("sd: switching to high spi speed")

        self.init_spi(baudrate)

        print("sd: card initialization complete")

    def init_card_v1(self):

        for i in range(_CMD_TIMEOUT):

            time.sleep_ms(50)

            self.cmd(55, 0)

            if self.cmd(41, 0) == 0:

                # SDSC card uses byte addressing

                self.cdv = 512

                print("sd: SDSC addressing enabled")

                return

        raise OSError("timeout waiting for v1 card")

    def init_card_v2(self):

        for i in range(_CMD_TIMEOUT):

            time.sleep_ms(50)

            self.cmd(58, 0, 4)

            self.cmd(55, 0)

            if self.cmd(41, 0x40000000) == 0:

                self.cmd(58, 0, -4)

                ocr = self.tokenbuf[0]

                if not ocr & 0x40:

                    # SDSC card

                    self.cdv = 512

                    print("sd: SD v2 SDSC card")

                else:

                    # SDHC/SDXC card

                    self.cdv = 1

                    print("sd: SDHC/SDXC card")

                return

        raise OSError("timeout waiting for v2 card")

    def cmd(self, cmd, arg, final=0, release=True, skip1=False):

        self.cs(0)

        # create and send command

        buf = self.cmdbuf

        buf[0] = 0x40 | cmd
        buf[1] = (arg >> 24) & 0xFF
        buf[2] = (arg >> 16) & 0xFF
        buf[3] = (arg >> 8) & 0xFF
        buf[4] = arg & 0xFF

        buf[5] = _crc7(buf, 5) | 0x01

        self.spi.write(buf)

        if skip1:
            self.spi.readinto(self.tokenbuf, 0xFF)

        # wait for response

        for i in range(_CMD_TIMEOUT):

            self.spi.readinto(self.tokenbuf, 0xFF)

            response = self.tokenbuf[0]

            if not (response & 0x80):

                if final < 0:

                    self.spi.readinto(
                        self.tokenbuf,
                        0xFF
                    )

                    final = -1 - final

                for j in range(final):
                    self.spi.write(b"\xff")

                if release:

                    self.cs(1)
                    self.spi.write(b"\xff")

                return response

        # timeout

        self.cs(1)
        self.spi.write(b"\xff")

        return -1

    def readinto(self, buf, release):

        self.cs(0)

        # wait for data token

        for i in range(_CMD_TIMEOUT):

            self.spi.readinto(
                self.tokenbuf,
                0xFF
            )

            if self.tokenbuf[0] == _TOKEN_DATA:
                break

            time.sleep_ms(1)

        else:

            self.cs(1)

            raise OSError("timeout waiting for response")

        # read data

        mv = self.dummybuf_memoryview

        if len(buf) != len(mv):
            mv = mv[:len(buf)]

        self.spi.write_readinto(mv, buf)

        # read checksum

        self.spi.write(b"\xff")
        self.spi.write(b"\xff")

        if release:

            self.cs(1)
            self.spi.write(b"\xff")

    def write(self, token, buf, release):

        self.cs(0)

        # send start token, data and checksum

        self.spi.read(1, token)
        self.spi.write(buf)

        self.spi.write(b"\xff")
        self.spi.write(b"\xff")

        # check response

        if (self.spi.read(1, 0xFF)[0] & 0x1F) != 0x05:

            self.cs(1)
            self.spi.write(b"\xff")

            return

        # wait for write to finish

        while self.spi.read(1, 0xFF)[0] == 0:
            pass

        if release:

            self.cs(1)
            self.spi.write(b"\xff")

    def write_token(self, token):

        self.cs(0)

        self.spi.read(1, token)
        self.spi.write(b"\xff")

        while self.spi.read(1, 0xFF)[0] == 0x00:
            pass

        self.cs(1)
        self.spi.write(b"\xff")

    def readblocks(self, block_num, buf):

        # ensure MOSI is high before transaction

        self.spi.write(b"\xff")

        nblocks = len(buf) // 512

        assert nblocks and not len(buf) % 512

        if nblocks == 1:

            # CMD17: single block read

            if self.cmd(
                17,
                block_num * self.cdv,
                release=False
            ) != 0:

                self.cs(1)

                raise OSError(5)

            self.readinto(buf, True)

        else:

            # CMD18: multiple block read

            if self.cmd(
                18,
                block_num * self.cdv,
                release=False
            ) != 0:

                self.cs(1)

                raise OSError(5)

            offset = 0
            mv = memoryview(buf)

            while nblocks:

                self.readinto(
                    mv[offset:offset + 512],
                    False
                )

                offset += 512
                nblocks -= 1

            if self.cmd(12, 0, skip1=True):
                raise OSError(5)

    def writeblocks(self, block_num, buf):

        # ensure MOSI is high before transaction

        self.spi.write(b"\xff")

        nblocks, err = divmod(len(buf), 512)

        assert nblocks and not err

        if nblocks == 1:

            # CMD24: single block write

            if self.cmd(
                24,
                block_num * self.cdv
            ) != 0:

                raise OSError(5)

            self.write(
                _TOKEN_DATA,
                buf,
                True
            )

        else:

            # CMD25: multiple block write

            if self.cmd(
                25,
                block_num * self.cdv,
                release=False
            ) != 0:

                self.cs(1)

                raise OSError(5)

            offset = 0
            mv = memoryview(buf)

            while nblocks:

                self.write(
                    _TOKEN_CMD25,
                    mv[offset:offset + 512],
                    False
                )

                offset += 512
                nblocks -= 1

            self.write_token(_TOKEN_STOP_TRAN)

    def ioctl(self, op, arg):

        if op == 1:
            return 0

        if op == 2:
            return 0

        if op == 3:
            return 0

        if op == 4:
            return self.sectors

        if op == 5:
            return 512

        return None
