namespace SubtitleExtractslator.Cli;

internal sealed record AppOptions(
    AppMode Mode,
    string? Command,
    IReadOnlyDictionary<string, string> Arguments)
{
    public static string HelpText => """
SubtitleExtractslator CLI

Usage:
SubtitleExtractslator.Cli --mode cli <command> [--key value ...] [--env "KEY=VALUE;KEY2=VALUE2"]
SubtitleExtractslator.Cli --mode mcp
SubtitleExtractslator.Cli --version
SubtitleExtractslator.Cli --capabilities
SubtitleExtractslator.Cli --guide
SubtitleExtractslator.Cli --help

Guide-first:
Run `--guide` before operational commands to get channel/install and fallback pointers.

Commands:
guide
probe --input <mediaFile> --lang <targetLang>
subtitle-timing-check --input <mediaFile> --subtitle <subtitleFile.srt>
opensubtitles-search --input <mediaFile> --lang <targetLang> --search-query-primary <query> --search-query-normalized <query> [--opensubtitles-endpoint <url>] [--opensubtitles-user-agent <ua>]
opensubtitles-download --input <mediaFile> --lang <targetLang> --output <subtitleFile> [--candidate-rank <n> | --file-id <id>] [--opensubtitles-endpoint <url>] [--opensubtitles-user-agent <ua>]
subtitle auth login --api-key <key> --username <user> --password <pass> [--opensubtitles-endpoint <url>] [--opensubtitles-user-agent <ua>]
subtitle auth aquire
subtitle auth status
subtitle auth clear
extract --input <mediaFile> --out <subtitleFile> [--prefer en]
translate --input <subtitleFile.srt> --lang <targetLang> --output <subtitleFile>
    [--cues-per-group <n>] [--body-size <n>] [--llm-retry-count <n>]
translate-batch --input-list <paths.txt> --lang <targetLang> --output-dir <folder>
    [--output-suffix <suffix>] [--cues-per-group <n>] [--body-size <n>] [--llm-retry-count <n>]

Global CLI options:
--version                       print the exact runtime package version
--capabilities                  print the version, commands and MCP tools as JSON
--env "KEY=VALUE;KEY2=VALUE2"  temporary per-command environment override
--help                          print this help text

MCP notes:
The MCP tool `translate` uses sampling for translation. Use --capabilities for the complete tool list.
""";

    public static AppOptions Parse(string[] args)
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var positional = new List<string>();
        var multiTokenOptionKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "input",
            "input-list",
            "output",
            "out",
            "subtitle",
            "mux-output",
            "output-dir",
            "opensubtitles-user-agent"
        };

        for (var i = 0; i < args.Length; i++)
        {
            var token = args[i];
            if (!token.StartsWith("--", StringComparison.Ordinal))
            {
                positional.Add(token);
                continue;
            }

            var key = token[2..];
            var value = "true";
            if (i + 1 < args.Length && !args[i + 1].StartsWith("--", StringComparison.Ordinal))
            {
                value = args[++i];
                if (multiTokenOptionKeys.Contains(key))
                {
                    while (i + 1 < args.Length && !args[i + 1].StartsWith("--", StringComparison.Ordinal))
                    {
                        value += " " + args[++i];
                    }
                }
            }

            map[key] = value;
        }

        if (map.ContainsKey("guide"))
        {
            map["command"] = "guide";
        }

        if (positional.Count > 0)
        {
            map["command"] = positional[0];
            if (positional.Count > 1)
            {
                map["command-2"] = positional[1];
            }

            if (positional.Count > 2)
            {
                map["command-3"] = positional[2];
            }
        }

        var mode = map.TryGetValue("mode", out var modeValue) && modeValue.Equals("mcp", StringComparison.OrdinalIgnoreCase)
            ? AppMode.Mcp
            : AppMode.Cli;

        map.TryGetValue("command", out var command);
        return new AppOptions(mode, command, map);
    }
}
