using SubtitleExtractslator.Cli;
using SixLabors.ImageSharp.PixelFormats;
using Xunit;

namespace SubtitleExtractslator.Tests;

/// <summary>
/// Self-contained round-trip tests for the native VOBSub (dvd_subtitle) subunit decoder.
/// The synthetic subunit packets below are built in-code from known bitmaps, so no
/// third-party or copyrighted media assets are required.
/// </summary>
public sealed class VobSubDecoderTests
{
    private const int Width = 64;
    private const int Height = 8;

    [Fact]
    public void Decode_SyntheticPacket_ShouldReconstructInterlacedFields()
    {
        // Final image rows: even rows come from field 1 (offset1), odd rows from field 2 (offset2).
        // Give each field a distinct pattern so the interleave is directly observable.
        var field1Rows = new byte[(Height + 1) / 2][];
        var field2Rows = new byte[Height / 2][];
        for (var i = 0; i < field1Rows.Length; i++)
        {
            field1Rows[i] = BuildRow(color: 0, inkStart: -1, inkEnd: -1); // field 1: plain background
        }

        for (var i = 0; i < field2Rows.Length; i++)
        {
            field2Rows[i] = BuildRow(color: 3, inkStart: 8, inkEnd: 23); // field 2: white block
        }

        var packet = BuildSubunitPacket(field1Rows, field2Rows);
        var state = new VobSubDecoderState();
        var image = VobSubDecoder.Decode(packet, state);

        Assert.NotNull(image);
        Assert.Equal(Width, image.Width);
        Assert.Equal(Height, image.Height);

        // Even rows: background (black). Odd rows: ink block rendered white by guess_palette.
        for (var row = 0; row < Height; row += 2)
        {
            AssertPixel(image, Width / 2, row, 0, 0, 0);
        }

        for (var row = 1; row < Height; row += 2)
        {
            AssertPixel(image, 12, row, 254, 254, 254);
            AssertPixel(image, 2, row, 0, 0, 0);
        }
    }

    [Fact]
    public void Decode_TwoFieldPatterns_ShouldPlaceEachFieldOnItsOwnParity()
    {
        // Field 1 carries a left-half block, field 2 a right-half block; parity mix-up would
        // swap the two blocks and fail this assertion.
        var field1Rows = new byte[(Height + 1) / 2][];
        var field2Rows = new byte[Height / 2][];
        for (var i = 0; i < field1Rows.Length; i++)
        {
            field1Rows[i] = BuildRow(color: 3, inkStart: 0, inkEnd: 15);
        }

        for (var i = 0; i < field2Rows.Length; i++)
        {
            field2Rows[i] = BuildRow(color: 3, inkStart: 48, inkEnd: 63);
        }

        var packet = BuildSubunitPacket(field1Rows, field2Rows);
        var image = VobSubDecoder.Decode(packet, new VobSubDecoderState());

        Assert.NotNull(image);
        for (var row = 0; row < Height; row += 2)
        {
            AssertPixel(image, 4, row, 254, 254, 254);
            AssertPixel(image, 56, row, 0, 0, 0);
        }

        for (var row = 1; row < Height; row += 2)
        {
            AssertPixel(image, 4, row, 0, 0, 0);
            AssertPixel(image, 56, row, 254, 254, 254);
        }
    }

    [Fact]
    public void Decode_TruncatedPacket_ShouldReturnNull()
    {
        var field1Rows = new[] { BuildRow(color: 0, inkStart: -1, inkEnd: -1) };
        var field2Rows = new[] { BuildRow(color: 0, inkStart: -1, inkEnd: -1) };
        var packet = BuildSubunitPacket(field1Rows, field2Rows);
        var truncated = packet[..(packet.Length / 2)];

        var image = VobSubDecoder.Decode(truncated, new VobSubDecoderState());
        Assert.Null(image);
    }

    private static void AssertPixel(VobSubDecodedImage image, int x, int y, byte r, byte g, byte b)
    {
        var pixel = image.Pixels[y * image.Width + x];
        Assert.Equal(r, pixel.R);
        Assert.Equal(g, pixel.G);
        Assert.Equal(b, pixel.B);
    }

    private static byte[] BuildRow(byte color, int inkStart, int inkEnd)
    {
        var row = new byte[Width];
        if (inkStart >= 0)
        {
            for (var x = inkStart; x <= inkEnd; x++)
            {
                row[x] = color;
            }
        }

        return row;
    }

    /// <summary>
    /// Builds a minimal valid 2-bit VOBSub subunit packet (ffmpeg dvdsubdec layout) whose two
    /// fields encode the given rows. Layout: [BE16 size][BE16 cmdPos][field1 RLE][field2 RLE][commands].
    /// </summary>
    private static byte[] BuildSubunitPacket(byte[][] field1Rows, byte[][] field2Rows)
    {
        var rle1 = EncodeRows(field1Rows);
        var rle2 = EncodeRows(field2Rows);

        var cmdPos = 4 + rle1.Length + rle2.Length;
        // date/next (4) + colormap (3) + alpha (3) + geometry (7) + offsets (5) + terminator (1)
        var packet = new byte[cmdPos + 23];

        WriteBE16(packet, 0, packet.Length);
        WriteBE16(packet, 2, cmdPos);
        rle1.CopyTo(packet, 4);
        rle2.CopyTo(packet, 4 + rle1.Length);

        var p = cmdPos;
        WriteBE16(packet, p, 0); // date
        WriteBE16(packet, p + 2, cmdPos); // next command position (terminates the chain)
        p += 4;

        packet[p++] = 0x03; // set colormap: identity [0,1,2,3]
        packet[p++] = 0x32; // colormap[3]=3, colormap[2]=2
        packet[p++] = 0x10; // colormap[1]=1, colormap[0]=0

        packet[p++] = 0x04; // set alpha: all opaque
        packet[p++] = 0xff;
        packet[p++] = 0xff;

        packet[p++] = 0x05; // geometry x1=0 x2=Width-1 y1=0 y2=Height-1
        packet[p++] = 0;
        packet[p++] = 0;
        packet[p++] = (byte)(Width - 1);
        packet[p++] = 0;
        packet[p++] = 0;
        packet[p++] = (byte)(Height - 1);

        packet[p++] = 0x06; // bitmap offsets
        WriteBE16(packet, p, 4);
        WriteBE16(packet, p + 2, 4 + rle1.Length);
        p += 4;

        packet[p] = 0xff; // end of commands
        return packet;
    }

    /// <summary>
    /// Encodes rows into the DVD 2-bit RLE code stream consumed by DecodeRun2bit.
    /// Run value v = (length &lt;&lt; 2) | color, emitted as:
    /// 4..15 -> [v]; 16..63 -> [v&gt;&gt;4, v&amp;15]; 64..255 -> [0, v&gt;&gt;4, v&amp;15]; else [0, v&gt;&gt;8, (v&gt;&gt;4)&amp;15, v&amp;15].
    /// </summary>
    private static byte[] EncodeRows(byte[][] rows)
    {
        var nibbles = new List<byte>();
        foreach (var row in rows)
        {
            var rowNibbleStart = nibbles.Count;
            var x = 0;
            while (x < row.Length)
            {
                var color = row[x];
                var run = 1;
                while (x + run < row.Length && row[x + run] == color && run < 63)
                {
                    run++;
                }

                AppendValue(nibbles, (run << 2) | color);
                x += run;
            }

            // The decoder byte-aligns at each field line end; pad odd nibble counts so the
            // padding bits are skipped rather than decoded as part of the next line.
            if ((nibbles.Count - rowNibbleStart) % 2 != 0)
            {
                nibbles.Add(0);
            }
        }

        // Pack nibbles MSB-first into bytes.
        var bytes = new byte[(nibbles.Count + 1) / 2];
        for (var i = 0; i < nibbles.Count; i++)
        {
            if (i % 2 == 0)
            {
                bytes[i / 2] = (byte)(nibbles[i] << 4);
            }
            else
            {
                bytes[i / 2] |= nibbles[i];
            }
        }

        return bytes;
    }

    private static void AppendValue(List<byte> nibbles, int v)
    {
        if (v <= 15)
        {
            nibbles.Add((byte)v);
        }
        else if (v <= 63)
        {
            nibbles.Add((byte)(v >> 4));
            nibbles.Add((byte)(v & 15));
        }
        else if (v <= 255)
        {
            nibbles.Add(0);
            nibbles.Add((byte)(v >> 4));
            nibbles.Add((byte)(v & 15));
        }
        else
        {
            nibbles.Add(0);
            nibbles.Add((byte)(v >> 8));
            nibbles.Add((byte)((v >> 4) & 15));
            nibbles.Add((byte)(v & 15));
        }
    }

    private static void WriteBE16(byte[] buffer, int offset, int value)
    {
        buffer[offset] = (byte)(value >> 8);
        buffer[offset + 1] = (byte)(value & 0xff);
    }
}
