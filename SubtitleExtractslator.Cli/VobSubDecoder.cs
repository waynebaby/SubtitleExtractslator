using System.Buffers.Binary;
using SixLabors.ImageSharp;
using SixLabors.ImageSharp.PixelFormats;

namespace SubtitleExtractslator.Cli;

/// <summary>
/// Native decoder for dvd_subtitle (VOBSub) subunit packets as stored in Matroska.
/// Faithful port of the ffmpeg libavcodec/dvdsubdec.c command/RLE semantics:
/// - packet: [BE16 size][BE16 first command offset] (HD variant uses BE32 offsets),
///   then a command chain (date + next offset + commands) carrying geometry (0x05/0x85),
///   bitmap offsets (0x06/0x86), colormap (0x03), alpha (0x04), HD palette (0x83), HD contrast (0x84).
/// - bitmap: 2-bit variable-length RLE (or 8-bit RLE for HD), split into two interlaced
///   fields (even/odd rows) decoded independently from offset1/offset2 and recombined
///   row-interleaved, byte-aligned at each field line end.
/// - palette: guess_palette level mapping (2-bit).
/// Only the last command group with valid bitmap offsets yields an image (ffmpeg keeps the last rect).
/// </summary>
internal sealed record VobSubDecodedImage(int Width, int Height, Rgba32[] Pixels);

internal sealed class VobSubDecoderState
{
    // colormap/alpha persist across packets in ffmpeg's decoder context (ctx->colormap / ctx->alpha).
    public byte[] Colormap { get; } = new byte[4];
    public byte[] Alpha { get; } = new byte[256];
}

internal static class VobSubDecoder
{
    public static VobSubDecodedImage? Decode(ReadOnlySpan<byte> packet, VobSubDecoderState state)
    {
        if (packet.Length < 10)
        {
            return null;
        }

        var bigOffsets = BinaryPrimitives.ReadUInt16BigEndian(packet) == 0;
        var offsetSize = bigOffsets ? 4 : 2;
        var cmdPos = bigOffsets ? 6 : 2;
        cmdPos = ReadOffset(packet, cmdPos, bigOffsets);

        // is_8bit and the HD YUV palette are per-packet locals in ffmpeg's decoder.
        var is8bit = false;
        byte[]? yuvPalette = null;

        VobSubDecodedImage? result = null;

        while (cmdPos > 0 && cmdPos < packet.Length - 2 - offsetSize)
        {
            var nextCmdPos = ReadOffset(packet, cmdPos + 2, bigOffsets);
            var pos = cmdPos + 2 + offsetSize;
            var x1 = 0;
            var y1 = 0;
            var x2 = 0;
            var y2 = 0;
            var offset1 = -1L;
            var offset2 = -1L;

            while (pos < packet.Length)
            {
                var cmd = packet[pos++];
                switch (cmd)
                {
                    case 0x00:
                    case 0x01:
                    case 0x02:
                        break;
                    case 0x03:
                        if (packet.Length - pos < 2) goto CommandsEnd;
                        state.Colormap[3] = (byte)(packet[pos] >> 4);
                        state.Colormap[2] = (byte)(packet[pos] & 0x0f);
                        state.Colormap[1] = (byte)(packet[pos + 1] >> 4);
                        state.Colormap[0] = (byte)(packet[pos + 1] & 0x0f);
                        pos += 2;
                        break;
                    case 0x04:
                        if (packet.Length - pos < 2) goto CommandsEnd;
                        state.Alpha[3] = (byte)(packet[pos] >> 4);
                        state.Alpha[2] = (byte)(packet[pos] & 0x0f);
                        state.Alpha[1] = (byte)(packet[pos + 1] >> 4);
                        state.Alpha[0] = (byte)(packet[pos + 1] & 0x0f);
                        pos += 2;
                        break;
                    case 0x05:
                    case 0x85:
                        if (packet.Length - pos < 6) goto CommandsEnd;
                        x1 = (packet[pos] << 4) | (packet[pos + 1] >> 4);
                        x2 = ((packet[pos + 1] & 0x0f) << 8) | packet[pos + 2];
                        y1 = (packet[pos + 3] << 4) | (packet[pos + 4] >> 4);
                        y2 = ((packet[pos + 4] & 0x0f) << 8) | packet[pos + 5];
                        if ((cmd & 0x80) != 0)
                        {
                            is8bit = true;
                        }

                        pos += 6;
                        break;
                    case 0x06:
                        if (packet.Length - pos < 4) goto CommandsEnd;
                        offset1 = BinaryPrimitives.ReadUInt16BigEndian(packet[pos..(pos + 2)]);
                        offset2 = BinaryPrimitives.ReadUInt16BigEndian(packet[(pos + 2)..(pos + 4)]);
                        pos += 4;
                        break;
                    case 0x86:
                        if (packet.Length - pos < 8) goto CommandsEnd;
                        offset1 = BinaryPrimitives.ReadUInt32BigEndian(packet[pos..(pos + 4)]);
                        offset2 = BinaryPrimitives.ReadUInt32BigEndian(packet[(pos + 4)..(pos + 8)]);
                        pos += 8;
                        break;
                    case 0x83:
                        if (packet.Length - pos < 768) goto CommandsEnd;
                        yuvPalette = packet.Slice(pos, 768).ToArray();
                        pos += 768;
                        break;
                    case 0x84:
                        if (packet.Length - pos < 256) goto CommandsEnd;
                        for (var i = 0; i < 256; i++)
                        {
                            state.Alpha[i] = (byte)(0xff - packet[pos + i]);
                        }

                        pos += 256;
                        break;
                    case 0xff:
                        goto CommandsEnd;
                    default:
                        goto CommandsEnd;
                }
            }

        CommandsEnd:
            if (offset1 >= 0 && offset2 >= 0 && offset1 < packet.Length && offset2 < packet.Length)
            {
                var w = Math.Max(0, x2 - x1 + 1);
                var h = Math.Max(0, y2 - y1 + 1);
                if (w > 0 && h > 1)
                {
                    var indices = new byte[w * h];

                    // DVD subpictures are field-based: offset1 carries the even rows and
                    // offset2 the odd rows of the same bitmap (verified against ffmpeg's
                    // interleaved [top0][bot0][top1][bot1]... buffer layout).
                    if (DecodeRle(indices, w, (h + 1) / 2, packet, (int)offset1, is8bit, rowStart: 0, rowStride: 2) < 0)
                    {
                        return null;
                    }

                    if (DecodeRle(indices, w, h / 2, packet, (int)offset2, is8bit, rowStart: 1, rowStride: 2) < 0)
                    {
                        return null;
                    }

                    result = RenderToRgba(indices, w, h, state, is8bit, yuvPalette);
                }
            }

            if (nextCmdPos <= cmdPos)
            {
                break;
            }

            cmdPos = nextCmdPos;
        }

        return result;
    }

    private static int ReadOffset(ReadOnlySpan<byte> packet, int offset, bool bigOffsets)
        => bigOffsets
            ? (int)BinaryPrimitives.ReadUInt32BigEndian(packet[offset..(offset + 4)])
            : BinaryPrimitives.ReadUInt16BigEndian(packet[offset..(offset + 2)]);

    private static int DecodeRle(byte[] bitmap, int w, int h, ReadOnlySpan<byte> buf, int start, bool is8bit, int rowStart = 0, int rowStride = 1)
    {
        if (start >= buf.Length)
        {
            return -1;
        }

        if (w <= 0 || h <= 0)
        {
            return -1;
        }

        var bitLen = (buf.Length - start) * 8;
        var reader = new MsbBitReader(buf, start);
        var x = 0;
        var y = 0;

        for (; ; )
        {
            if (reader.BitsRead > bitLen)
            {
                return -1;
            }

            int len;
            int color;
            if (is8bit)
            {
                len = DecodeRun8bit(ref reader, out color);
            }
            else
            {
                len = DecodeRun2bit(ref reader, out color);
            }

            if (len != int.MaxValue && len > w - x)
            {
                return -1;
            }

            len = Math.Min(len, w - x);
            for (var i = 0; i < len; i++)
            {
                bitmap[(rowStart + y * rowStride) * w + x + i] = (byte)color;
            }

            x += len;
            if (x >= w)
            {
                y++;
                if (y >= h)
                {
                    break;
                }

                x = 0;
                reader.AlignToByte();
            }
        }

        return 0;
    }

    private static int DecodeRun2bit(ref MsbBitReader reader, out int color)
    {
        uint v = 0;
        for (uint t = 1; v < t && t <= 0x40; t <<= 2)
        {
            v = (v << 4) | (uint)reader.GetBits(4);
        }

        color = (int)(v & 3);
        if (v < 4)
        {
            return int.MaxValue; // code for "fill rest of line"
        }

        return (int)(v >> 2);
    }

    private static int DecodeRun8bit(ref MsbBitReader reader, out int color)
    {
        var hasRun = reader.GetBits(1) != 0;
        var wide = reader.GetBits(1) != 0;
        color = reader.GetBits(2 + 6 * (wide ? 1 : 0));

        int len;
        if (hasRun)
        {
            if (reader.GetBits(1) != 0)
            {
                len = reader.GetBits(7);
                if (len == 0)
                {
                    len = int.MaxValue; // fill rest of line
                }
                else
                {
                    len += 9;
                }
            }
            else
            {
                len = reader.GetBits(3) + 2;
            }
        }
        else
        {
            len = 1;
        }

        return len;
    }

    private static VobSubDecodedImage RenderToRgba(byte[] indices, int w, int h, VobSubDecoderState state, bool is8bit, byte[]? yuvPalette)
    {
        var palette = is8bit && yuvPalette is not null
            ? BuildYuvPalette(state, yuvPalette)
            : BuildGuessPalette(state);
        var pixels = new Rgba32[w * h];
        for (var i = 0; i < pixels.Length; i++)
        {
            var entry = palette[indices[i]];
            // Composite over black so transparent/background pixels stay black and
            // ink keeps its luminance for OCR.
            var a = entry.A;
            pixels[i] = new Rgba32(
                (byte)(entry.R * a / 255),
                (byte)(entry.G * a / 255),
                (byte)(entry.B * a / 255),
                255);
        }

        return new VobSubDecodedImage(w, h, pixels);
    }

    private static Rgba32[] BuildYuvPalette(VobSubDecoderState state, byte[] yuv)
    {
        // Port of ffmpeg yuv_a_to_rgba() with standard BT.601 video-range conversion
        // (ffmpeg uses fixed-point CCIR601 macros; float approximation is visually equivalent for OCR).
        var palette = new Rgba32[256];
        for (var i = 0; i < 256; i++)
        {
            var yy = yuv[i * 3];
            var cr = yuv[i * 3 + 1];
            var cb = yuv[i * 3 + 2];
            var luma = 1.164f * (yy - 16);
            var r = Clamp255(luma + 1.596f * (cr - 128));
            var g = Clamp255(luma - 0.813f * (cr - 128) - 0.391f * (cb - 128));
            var b = Clamp255(luma + 2.018f * (cb - 128));
            palette[i] = new Rgba32((byte)r, (byte)g, (byte)b, state.Alpha[i]);
        }

        return palette;
    }

    private static byte Clamp255(float value)
        => (byte)Math.Clamp((int)Math.Round(value), 0, 255);

    private static Rgba32[] BuildGuessPalette(VobSubDecoderState state)
    {
        var palette = new Rgba32[256];

        // Port of ffmpeg guess_palette() for the 2-bit path (no IFO palette available for mkv rips).
        var colorUsed = new int[16];
        var nbOpaqueColors = 0;
        for (var i = 0; i < 4; i++)
        {
            if (state.Alpha[i] != 0 && colorUsed[state.Colormap[i]] == 0)
            {
                colorUsed[state.Colormap[i]] = 1;
                nbOpaqueColors++;
            }
        }

        if (nbOpaqueColors == 0)
        {
            return palette;
        }

        int[][] levelMap =
        [
            [0xff],
            [0x00, 0xff],
            [0x00, 0x80, 0xff],
            [0x00, 0x55, 0xaa, 0xff],
        ];

        const int subtitleColor = 0xffffff;
        var j = 0;
        Array.Clear(colorUsed, 0, colorUsed.Length);
        var rgba = new uint[4];
        for (var i = 0; i < 4; i++)
        {
            if (state.Alpha[i] == 0)
            {
                continue;
            }

            if (colorUsed[state.Colormap[i]] == 0)
            {
                var levels = levelMap[nbOpaqueColors - 1];
                var level = levels[Math.Min(j, levels.Length - 1)];
                var r = (((subtitleColor >> 16) & 0xff) * level) >> 8;
                var g = (((subtitleColor >> 8) & 0xff) * level) >> 8;
                var b = ((subtitleColor & 0xff) * level) >> 8;
                rgba[i] = (uint)(b | (g << 8) | (r << 16) | (state.Alpha[i] * 17 << 24));
                colorUsed[state.Colormap[i]] = i + 1;
                j++;
            }
            else
            {
                rgba[i] = rgba[colorUsed[state.Colormap[i]] - 1] & 0x00ffffffu
                    | (uint)(state.Alpha[i] * 17 << 24);
            }
        }

        for (var i = 0; i < 4; i++)
        {
            palette[i] = new Rgba32(
                (byte)((rgba[i] >> 16) & 0xff),
                (byte)((rgba[i] >> 8) & 0xff),
                (byte)(rgba[i] & 0xff),
                (byte)((rgba[i] >> 24) & 0xff));
        }

        return palette;
    }

    private ref struct MsbBitReader
    {
        private ReadOnlySpan<byte> _buf;
        private int _pos;
        private int _bitPos;
        private readonly int _start;

        public MsbBitReader(ReadOnlySpan<byte> buf, int start)
        {
            _buf = buf;
            _pos = start;
            _bitPos = 0;
            _start = start;
        }

        public int BitsRead => (_pos - _start) * 8 + _bitPos;

        public int GetBits(int count)
        {
            var v = 0;
            for (var i = 0; i < count; i++)
            {
                var bit = _pos < _buf.Length ? (_buf[_pos] >> (7 - _bitPos)) & 1 : 0;
                v = (v << 1) | bit;
                _bitPos++;
                if (_bitPos == 8)
                {
                    _bitPos = 0;
                    _pos++;
                }
            }

            return v;
        }

        public void AlignToByte()
        {
            if (_bitPos != 0)
            {
                _bitPos = 0;
                _pos++;
            }
        }
    }
}
