using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Extensions.DependencyInjection;
using ModelContextProtocol;

namespace SubtitleExtractslator.Cli;

internal static partial class RuntimeContract
{
    public const string Name = "SubtitleExtractslator.Cli";

    public static string? Describe(AppOptions options)
    {
        if (options.Mode != AppMode.Cli || options.Command is not null || options.Arguments.ContainsKey("help"))
        {
            return null;
        }

        if (options.Arguments.ContainsKey("version"))
        {
            return Version;
        }

        if (!options.Arguments.ContainsKey("capabilities"))
        {
            return null;
        }

        var capabilities = new RuntimeCapabilities(
            Name,
            Version,
            ["cli", "mcp"],
            ["guide", "probe", "subtitle-timing-check", "opensubtitles-search", "opensubtitles-download",
             "subtitle", "extract", "translate", "translate-batch"],
            ["probe", "subtitle_timing_check", "opensubtitles_search", "opensubtitles_download",
             "extract", "ffmpeg_set_bin_dir", "translate"]);
        return JsonSerializer.Serialize(capabilities, ToolJsonContext.Default.RuntimeCapabilities);
    }

    public static void ConfigureMcp(IServiceCollection services)
    {
        services.AddSingleton(new WorkflowOrchestrator(ModeContext.Mcp));
        services.AddMcpServer(options => options.ServerInfo = new() { Name = Name, Version = Version })
            .WithStdioServerTransport()
            .WithTools<SubtitleMcpTools>(CreateToolOptions());
    }

    internal static JsonSerializerOptions CreateToolOptions()
    {
        // Preserve the SDK's protocol converters and resolve application types before any reflection fallback.
        var options = new JsonSerializerOptions(McpJsonUtilities.DefaultOptions);
        options.TypeInfoResolverChain.Insert(0, ToolJsonContext.Default);
        options.MakeReadOnly();
        return options;
    }
}

internal sealed record RuntimeCapabilities(string Name, string Version, string[] Modes, string[] Commands, string[] McpTools);

// MCP exports the schema of each closed result wrapper during startup, before a tool has been invoked.
[JsonSourceGenerationOptions(GenerationMode = JsonSourceGenerationMode.Metadata, PropertyNamingPolicy = JsonKnownNamingPolicy.CamelCase)]
[JsonSerializable(typeof(RuntimeCapabilities))]
[JsonSerializable(typeof(McpToolResult<ProbeResult>))]
[JsonSerializable(typeof(McpToolResult<SubtitleTimingCheckResult>))]
[JsonSerializable(typeof(McpToolResult<OpenSubtitlesResult>))]
[JsonSerializable(typeof(McpToolResult<OpenSubtitlesDownloadResult>))]
[JsonSerializable(typeof(McpToolResult<ExtractionResult>))]
[JsonSerializable(typeof(McpToolResult<FfmpegPathUpdateResult>))]
[JsonSerializable(typeof(McpToolResult<WorkflowResult>))]
[JsonSerializable(typeof(McpToolError))]
[JsonSerializable(typeof(int?))]
internal partial class ToolJsonContext : JsonSerializerContext
{
}
