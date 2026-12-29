using System.Reflection;
using System.Text.Json;
using System.Text.Json.Schema;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Options;
using ModelContextProtocol.Server;
using SubtitleExtractslator.Cli;
using Xunit;

namespace SubtitleExtractslator.Tests;

public sealed class RuntimeContractTests
{
    [Theory]
    [InlineData("--version")]
    [InlineData("--mode cli --version")]
    [InlineData("--VERSION")]
    [InlineData("--version --quiet")]
    public void VersionReturnsTheExactBuildVersionWithoutTheSourceRevision(string arguments)
    {
        var build = typeof(RuntimeContract).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>();
        Assert.NotNull(build);
        var expected = build.InformationalVersion.Split('+')[0];
        Assert.NotEmpty(expected);
        Assert.Equal(expected, RuntimeContract.Describe(AppOptions.Parse(arguments.Split(' '))));
    }

    [Theory]
    [InlineData("--mode mcp --version")]
    [InlineData("--help --capabilities")]
    [InlineData("--guide --version")]
    [InlineData("probe --input clip.mkv --lang zh --capabilities")]
    public void MetadataFlagsDoNotReplaceAnExistingCommandOrTheMcpTransport(string arguments)
        => Assert.Null(RuntimeContract.Describe(AppOptions.Parse(arguments.Split(' '))));

    [Fact]
    public void CapabilitiesMatchTheConfiguredServerAndItsActualToolSchemas()
    {
        var json = Assert.IsType<string>(RuntimeContract.Describe(AppOptions.Parse(["--capabilities"])));
        Assert.DoesNotContain('\n', json);
        using var document = JsonDocument.Parse(json);
        var root = document.RootElement;
        Assert.Equal("SubtitleExtractslator.Cli", root.GetProperty("name").GetString());
        Assert.Equal(RuntimeContract.Describe(AppOptions.Parse(["--version"])), root.GetProperty("version").GetString());
        Assert.Equal(new[] { "cli", "mcp" }, root.GetProperty("modes").EnumerateArray().Select(mode => mode.GetString()));
        Assert.Contains("translate-batch", root.GetProperty("commands").EnumerateArray().Select(command => command.GetString()));

        var services = new ServiceCollection();
        services.AddLogging();
        RuntimeContract.ConfigureMcp(services);
        using var provider = services.BuildServiceProvider();
        var server = provider.GetRequiredService<IOptions<McpServerOptions>>().Value.ServerInfo;
        Assert.NotNull(server);
        Assert.Equal(root.GetProperty("name").GetString(), server.Name);
        Assert.Equal(root.GetProperty("version").GetString(), server.Version);

        var tools = provider.GetServices<McpServerTool>().Select(tool => tool.ProtocolTool).ToDictionary(tool => tool.Name);
        Assert.Equal(root.GetProperty("mcpTools").EnumerateArray().Select(tool => tool.GetString()).Order(), tools.Keys.Order());
        var translate = tools["translate"].InputSchema.GetProperty("properties");
        Assert.True(translate.TryGetProperty("cuesPerGroup", out _));
        Assert.False(translate.TryGetProperty("mcpServer", out _));
        Assert.True(tools["ffmpeg_set_bin_dir"].InputSchema.GetProperty("properties").TryGetProperty("persistToMcpConfig", out _));
    }

    [Theory]
    [InlineData(typeof(McpToolResult<ProbeResult>))]
    [InlineData(typeof(McpToolResult<SubtitleTimingCheckResult>))]
    [InlineData(typeof(McpToolResult<OpenSubtitlesResult>))]
    [InlineData(typeof(McpToolResult<OpenSubtitlesDownloadResult>))]
    [InlineData(typeof(McpToolResult<ExtractionResult>))]
    [InlineData(typeof(McpToolResult<FfmpegPathUpdateResult>))]
    [InlineData(typeof(McpToolResult<WorkflowResult>))]
    public void EveryMcpResultSchemaCanBeExportedWithoutReflection(Type resultType)
    {
        // The SDK exports the return schema while materializing the tools, even for a simple tools/list.
        var options = RuntimeContract.CreateToolOptions();
        Assert.Same(ToolJsonContext.Default, options.TypeInfoResolverChain[0]);
        var schema = ToolJsonContext.Default.Options.GetJsonSchemaAsNode(resultType);
        Assert.NotNull(schema["properties"]?["ok"]);
        Assert.NotNull(schema["properties"]?["data"]);
        Assert.NotNull(schema["properties"]?["error"]);
    }

    [Fact]
    public void ProbeSuccessKeepsTheSdkWireFormatAndNestedTrackDetails()
    {
        var result = McpToolResult<ProbeResult>.Success(new ProbeResult(
            "clip.mkv", "zh", false, [new SubtitleTrack(1, 0, "eng", "English", "subrip")]));
        var wire = JsonSerializer.SerializeToElement(result, RuntimeContract.CreateToolOptions());
        Assert.True(wire.GetProperty("ok").GetBoolean());
        Assert.Equal("eng", wire.GetProperty("data").GetProperty("tracks")[0].GetProperty("language").GetString());
        Assert.False(wire.TryGetProperty("error", out _));
    }

    [Fact]
    public void FailedExtractionPreservesTheErrorAndOmitsAbsentData()
    {
        var result = McpToolResult<ExtractionResult>.Failure("missing_input", "Missing clip", null, "Choose a file");
        var wire = JsonSerializer.SerializeToElement(result, RuntimeContract.CreateToolOptions());
        Assert.False(wire.GetProperty("ok").GetBoolean());
        Assert.False(wire.TryGetProperty("data", out _));
        Assert.Equal("missing_input", wire.GetProperty("error").GetProperty("code").GetString());
        Assert.Equal("Choose a file", wire.GetProperty("error").GetProperty("guidance").GetString());
    }

    [Theory]
    [InlineData("null", null)]
    [InlineData("0", 0)]
    [InlineData("2147483647", int.MaxValue)]
    public void TranslateOptionalIntegersUseGeneratedMetadata(string input, int? expected)
    {
        var metadata = ToolJsonContext.Default.GetTypeInfo(typeof(int?));
        Assert.NotNull(metadata);
        Assert.Equal(expected, (int?)JsonSerializer.Deserialize(input, metadata));
    }
}
