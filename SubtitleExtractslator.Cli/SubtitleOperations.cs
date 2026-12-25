using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using ModelContextProtocol.Protocol;
using SixLabors.ImageSharp;
using SixLabors.ImageSharp.PixelFormats;

namespace SubtitleExtractslator.Cli;

internal sealed class SubtitleOperations
{
    private static readonly HttpClient BitmapOcrHttp = new();
    private readonly ModeContext _modeContext;

    public SubtitleOperations(ModeContext modeContext)
    {
        _modeContext = modeContext;
    }

    public async Task<ProbeResult> ProbeTracksAsync(string input, string targetLanguage)
    {
        CliRuntimeLog.Info("probe", $"Start probe. input={input} target={targetLanguage}");
        EnsureInputPathExists(input);
        if (Path.GetExtension(input).Equals(".srt", StringComparison.OrdinalIgnoreCase))
        {
            var inferred = InferLanguageFromFileName(input);
            var srtTracks = new List<SubtitleTrack> { new(0, 0, inferred, "subtitle-file", "srt") };
            var hasTargetFromSrt = inferred.Equals(targetLanguage, StringComparison.OrdinalIgnoreCase);
            CliRuntimeLog.Info("probe", $"Input is SRT. inferredLanguage={inferred} hasTarget={hasTargetFromSrt}");
            return new ProbeResult(input, targetLanguage, hasTargetFromSrt, srtTracks);
        }

        var tracks = await ProbeWithFfprobeAsync(input);
        var hasTarget = tracks.Any(x => x.Language.Equals(targetLanguage, StringComparison.OrdinalIgnoreCase));
        CliRuntimeLog.Info("probe", $"ffprobe tracks={tracks.Count} hasTarget={hasTarget}");
        return new ProbeResult(input, targetLanguage, hasTarget, tracks);
    }

    public async Task<SubtitleTimingCheckResult> CheckSubtitleTimingAsync(string input, string subtitle)
    {
        CliRuntimeLog.Info("timing-check", $"Start timing check. input={input} subtitle={subtitle}");
        EnsureInputPathExists(input);
        EnsureInputPathExists(subtitle);

        if (Path.GetExtension(input).Equals(".srt", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException("subtitle-timing-check requires media input as --input, not subtitle file.");
        }

        if (!Path.GetExtension(subtitle).Equals(".srt", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException("subtitle-timing-check currently supports SRT subtitle input only.");
        }

        var videoDuration = await ProbeMediaDurationWithFfprobeAsync(input);
        var cues = await LoadSrtAsync(subtitle);
        var cueCount = cues.Count;
        var subtitleLastCueEnd = cueCount == 0
            ? TimeSpan.Zero
            : cues.Max(x => x.End);

        var threshold = TimeSpan.FromMinutes(10);
        var absoluteDifference = (videoDuration - subtitleLastCueEnd).Duration();
        var isWithinThreshold = cueCount > 0 && absoluteDifference < threshold;
        var verdict = cueCount == 0
            ? "subtitle_has_no_cues"
            : isWithinThreshold
                ? "duration_close_enough"
                : "duration_too_far";

        var result = new SubtitleTimingCheckResult(
            input,
            subtitle,
            cueCount,
            RoundSeconds(videoDuration),
            RoundSeconds(subtitleLastCueEnd),
            RoundSeconds(absoluteDifference),
            RoundSeconds(threshold),
            isWithinThreshold,
            verdict);

        CliRuntimeLog.Info(
            "timing-check",
            $"Completed. cueCount={result.SubtitleCueCount} diffSeconds={result.AbsoluteDifferenceSeconds:0.###} thresholdSeconds={result.ThresholdSeconds:0.###} withinThreshold={result.IsWithinThreshold}");

        return result;
    }

    public Task<OpenSubtitlesResult> SearchOpenSubtitlesAsync(
        string input,
        string targetLanguage,
        OpenSubtitlesSearchQueries queries,
        OpenSubtitlesCredentials? credentials)
    {
        CliRuntimeLog.Info("opensubtitles", $"Searching candidates. input={input} target={targetLanguage}");
        var mock = Environment.GetEnvironmentVariable("OPENSUBTITLES_MOCK");
        if (!string.IsNullOrWhiteSpace(mock))
        {
            var candidates = new List<SubtitleCandidate>
            {
                new(1, targetLanguage, 0.92, $"{Path.GetFileNameWithoutExtension(input)}.{targetLanguage}.srt", "mock-source")
            };

            CliRuntimeLog.Info("opensubtitles", $"Mock candidate generated. count={candidates.Count}");

            return Task.FromResult(new OpenSubtitlesResult(input, targetLanguage, candidates));
        }

        var accessor = OpenSubtitlesAccessor.Create(credentials);
        if (accessor is null)
        {
            throw OpenSubtitlesAuthException.ReloginRequired("OpenSubtitles sk auth is empty.");
        }

        return SearchOpenSubtitlesWithAccessorAsync(input, targetLanguage, queries, accessor);
    }

    public async Task<string> DownloadOpenSubtitleAsync(SubtitleCandidate candidate, string outputPath, OpenSubtitlesCredentials? credentials)
    {
        if (candidate.Source.Equals("mock-source", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException("Mock OpenSubtitles candidate cannot be adopted as a real subtitle file.");
        }

        var accessor = OpenSubtitlesAccessor.Create(credentials);
        if (accessor is null)
        {
            throw OpenSubtitlesAuthException.ReloginRequired("OpenSubtitles candidate adoption auth is unavailable.");
        }

        CliRuntimeLog.Info("opensubtitles", $"Downloading candidate. fileId={candidate.FileId ?? "n/a"} name={candidate.Name}");
        await accessor.DownloadCandidateToFileAsync(candidate, outputPath);
        CliRuntimeLog.Info("opensubtitles", $"Candidate downloaded to: {outputPath}");
        return outputPath;
    }

    public async Task<OpenSubtitlesDownloadResult> DownloadOpenSubtitleAsync(
        string input,
        string targetLanguage,
        string outputPath,
        int candidateRank,
        string? fileId,
        OpenSubtitlesCredentials? credentials)
    {
        if (candidateRank <= 0)
        {
            throw new InvalidOperationException("OpenSubtitles candidate rank must be greater than 0.");
        }

        EnsureInputPathExists(input);
        var accessor = OpenSubtitlesAccessor.Create(credentials);
        if (accessor is null)
        {
            throw OpenSubtitlesAuthException.ReloginRequired("OpenSubtitles download auth is unavailable.");
        }

        SubtitleCandidate candidate;
        string strategy;
        if (!string.IsNullOrWhiteSpace(fileId))
        {
            strategy = "direct-file-id";
            candidate = new SubtitleCandidate(
                1,
                NormalizeLanguageToken(targetLanguage),
                0,
                $"opensubtitles-file-{fileId}",
                "opensubtitles",
                null,
                fileId.Trim());
        }
        else
        {
            strategy = "search-rank";
            var searchQueries = BuildSearchQueriesFromInput(input);
            var search = await SearchOpenSubtitlesWithAccessorAsync(input, targetLanguage, searchQueries, accessor);
            if (search.Candidates.Count == 0)
            {
                throw new InvalidOperationException("OpenSubtitles search returned no candidates to download.");
            }

            candidate = search.Candidates
                .OrderBy(x => x.Rank)
                .Skip(candidateRank - 1)
                .FirstOrDefault()
                ?? throw new InvalidOperationException($"OpenSubtitles candidate rank {candidateRank} is out of range. candidates={search.Candidates.Count}.");
        }

        var downloaded = await DownloadOpenSubtitleAsync(candidate, outputPath, credentials);
        return new OpenSubtitlesDownloadResult(
            input,
            targetLanguage,
            downloaded,
            strategy,
            candidateRank,
            candidate.FileId,
            candidate.Name);
    }

    public async Task<OpenSubtitlesDownloadResult> DownloadOpenSubtitleByFileIdAsync(
        string fileId,
        string outputPath,
        OpenSubtitlesCredentials? credentials)
    {
        if (string.IsNullOrWhiteSpace(fileId))
        {
            throw new InvalidOperationException("OpenSubtitles download requires a non-empty fileId from a previous search result.");
        }

        var accessor = OpenSubtitlesAccessor.Create(credentials);
        if (accessor is null)
        {
            throw OpenSubtitlesAuthException.ReloginRequired("OpenSubtitles download auth is unavailable.");
        }

        var normalizedFileId = fileId.Trim();
        var candidate = new SubtitleCandidate(
            1,
            "unknown",
            0,
            $"opensubtitles-file-{normalizedFileId}",
            "opensubtitles",
            null,
            normalizedFileId);

        var downloaded = await DownloadOpenSubtitleAsync(candidate, outputPath, credentials);
        return new OpenSubtitlesDownloadResult(
            string.Empty,
            "unknown",
            downloaded,
            "direct-file-id",
            1,
            normalizedFileId,
            candidate.Name);
    }

    private static async Task<OpenSubtitlesResult> SearchOpenSubtitlesWithAccessorAsync(
        string input,
        string targetLanguage,
        OpenSubtitlesSearchQueries queries,
        OpenSubtitlesAccessor accessor)
    {
        try
        {
            ValidateSearchQueries(queries);
            var primaryQuery = queries.SearchQueryPrimary.Trim();
            var normalizedQuery = queries.SearchQueryNormalized.Trim();

            var primaryTargetCandidates = await SearchCandidatesAsync(accessor, primaryQuery, targetLanguage, "primary-target-language");
            if (primaryTargetCandidates.Count > 0)
            {
                return new OpenSubtitlesResult(input, targetLanguage, primaryTargetCandidates);
            }

            if (string.IsNullOrWhiteSpace(normalizedQuery)
                || normalizedQuery.Equals(primaryQuery, StringComparison.OrdinalIgnoreCase))
            {
                CliRuntimeLog.Info("opensubtitles", "Fallback query is empty or duplicate. Returning empty candidate list.");
                return new OpenSubtitlesResult(input, targetLanguage, new List<SubtitleCandidate>());
            }

            var normalizedTargetCandidates = await SearchCandidatesAsync(accessor, normalizedQuery, targetLanguage, "normalized-target-language");
            if (normalizedTargetCandidates.Count > 0)
            {
                return new OpenSubtitlesResult(input, targetLanguage, normalizedTargetCandidates);
            }

            var primaryAnyLanguageCandidates = await SearchCandidatesAsync(accessor, primaryQuery, null, "primary-any-language");
            if (primaryAnyLanguageCandidates.Count > 0)
            {
                return new OpenSubtitlesResult(input, targetLanguage, primaryAnyLanguageCandidates);
            }

            var normalizedAnyLanguageCandidates = await SearchCandidatesAsync(accessor, normalizedQuery, null, "normalized-any-language");
            return new OpenSubtitlesResult(input, targetLanguage, normalizedAnyLanguageCandidates);
        }
        catch (OpenSubtitlesAuthException)
        {
            throw;
        }
        catch (Exception ex)
        {
            CliRuntimeLog.Warn("opensubtitles", $"Real search failed. Returning empty candidate list. reason={ex.Message}");
            return new OpenSubtitlesResult(input, targetLanguage, new List<SubtitleCandidate>());
        }
    }

    public static OpenSubtitlesSearchQueries BuildSearchQueriesFromInput(string input)
    {
        var primaryQuery = BuildPrimaryOpenSubtitlesQuery(input);
        var normalizedQuery = BuildEpisodeStyleFallbackQuery(input);
        return new OpenSubtitlesSearchQueries(primaryQuery, normalizedQuery);
    }

    private static void ValidateSearchQueries(OpenSubtitlesSearchQueries queries)
    {
        if (string.IsNullOrWhiteSpace(queries.SearchQueryPrimary))
        {
            throw new InvalidOperationException("OpenSubtitles search requires non-empty searchQueryPrimary.");
        }

        if (string.IsNullOrWhiteSpace(queries.SearchQueryNormalized))
        {
            throw new InvalidOperationException("OpenSubtitles search requires non-empty searchQueryNormalized.");
        }
    }

    private static async Task<List<SubtitleCandidate>> SearchCandidatesAsync(
        OpenSubtitlesAccessor accessor,
        string query,
        string? targetLanguage,
        string stage)
    {
        if (string.IsNullOrWhiteSpace(query))
        {
            CliRuntimeLog.Info("opensubtitles", $"Search stage={stage} skipped because query is empty.");
            return new List<SubtitleCandidate>();
        }

        var languageLabel = string.IsNullOrWhiteSpace(targetLanguage) ? "any" : targetLanguage;
        CliRuntimeLog.Info("opensubtitles", $"Search stage={stage} query={query} lang={languageLabel}");
        var candidates = await accessor.SearchAsync(query, targetLanguage ?? "und", maxResults: 5);
        CliRuntimeLog.Info("opensubtitles", $"Search stage={stage} completed. candidateCount={candidates.Count}");
        return candidates;
    }

    private static string BuildPrimaryOpenSubtitlesQuery(string input)
        => NormalizeSearchToken(Path.GetFileNameWithoutExtension(input));

    private static string BuildEpisodeStyleFallbackQuery(string input)
    {
        var fileNameToken = NormalizeSearchToken(Path.GetFileNameWithoutExtension(input));
        var parentToken = NormalizeSearchToken(Path.GetFileName(Path.GetDirectoryName(input) ?? string.Empty));

        var seriesOrTitle = fileNameToken;
        if (ContainsEpisodeMarker(fileNameToken) && !string.IsNullOrWhiteSpace(parentToken))
        {
            seriesOrTitle = parentToken;
        }

        if (string.IsNullOrWhiteSpace(seriesOrTitle))
        {
            seriesOrTitle = parentToken;
        }

        if (string.IsNullOrWhiteSpace(seriesOrTitle))
        {
            seriesOrTitle = "unknown";
        }

        var (season, episode) = TryParseSeasonEpisode(input);
        return $"{seriesOrTitle} s{season:00}e{episode:00}";
    }

    private static (int Season, int Episode) TryParseSeasonEpisode(string text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return (0, 0);
        }

        var direct = Regex.Match(text, @"\bs(?<season>\d{1,2})[\s._-]*e(?<episode>\d{1,2})\b", RegexOptions.IgnoreCase);
        if (direct.Success
            && int.TryParse(direct.Groups["season"].Value, NumberStyles.None, CultureInfo.InvariantCulture, out var season)
            && int.TryParse(direct.Groups["episode"].Value, NumberStyles.None, CultureInfo.InvariantCulture, out var episode))
        {
            return (Math.Clamp(season, 0, 99), Math.Clamp(episode, 0, 99));
        }

        var compact = Regex.Match(text, @"\b(?<season>\d{1,2})x(?<episode>\d{1,2})\b", RegexOptions.IgnoreCase);
        if (compact.Success
            && int.TryParse(compact.Groups["season"].Value, NumberStyles.None, CultureInfo.InvariantCulture, out season)
            && int.TryParse(compact.Groups["episode"].Value, NumberStyles.None, CultureInfo.InvariantCulture, out episode))
        {
            return (Math.Clamp(season, 0, 99), Math.Clamp(episode, 0, 99));
        }

        return (0, 0);
    }

    private static bool ContainsEpisodeMarker(string value)
    {
        if (string.IsNullOrWhiteSpace(value))
        {
            return false;
        }

        return Regex.IsMatch(value, @"\bs\d{1,2}[\s._-]*e\d{1,2}\b", RegexOptions.IgnoreCase)
            || Regex.IsMatch(value, @"\b\d{1,2}x\d{1,2}\b", RegexOptions.IgnoreCase);
    }

    private static string NormalizeSearchToken(string value)
    {
        if (string.IsNullOrWhiteSpace(value))
        {
            return string.Empty;
        }

        var normalized = value.Trim();
        normalized = Regex.Replace(normalized, @"[._-]+", " ");
        normalized = Regex.Replace(normalized, @"\bs\d{1,2}[\s._-]*e\d{1,2}\b", string.Empty, RegexOptions.IgnoreCase);
        normalized = Regex.Replace(normalized, @"\b\d{1,2}x\d{1,2}\b", string.Empty, RegexOptions.IgnoreCase);
        normalized = Regex.Replace(
            normalized,
            @"\b(480p|576p|720p|1080p|2160p|x264|x265|h\.?264|h\.?265|webrip|web[- ]?dl|bluray|brrip|hdrip|amzn|nf|hmax|ddp\d(\.\d)?|aac\d(\.\d)?)\b",
            string.Empty,
            RegexOptions.IgnoreCase);
        normalized = Regex.Replace(normalized, @"\s+", " ").Trim();
        return normalized.ToLowerInvariant();
    }

    public async Task<ExtractionResult> ExtractSubtitleAsync(string input, string output, string preferredLanguage)
    {
        CliRuntimeLog.Info("extract", $"Start extract. input={input} output={output} preferred={preferredLanguage}");
        EnsureInputPathExists(input);
        if (Path.GetExtension(input).Equals(".srt", StringComparison.OrdinalIgnoreCase))
        {
            File.Copy(input, output, overwrite: true);
            var inferred = InferLanguageFromFileName(input);
            CliRuntimeLog.Info("extract", "Input is SRT. Copy completed.");
            return new ExtractionResult(input, output, inferred, "copied-input-srt");
        }

        var tracks = await ProbeWithFfprobeAsync(input);
        var selected = SelectBestTrack(tracks, preferredLanguage);

        if (selected is null)
        {
            throw new InvalidOperationException("No subtitle track found in source media.");
        }

        var ffmpeg = ResolveExecutable("ffmpeg");
        if (IsBitmapSubtitleCodec(selected.CodecName))
        {
            if (selected.CodecName.Equals("dvd_subtitle", StringComparison.OrdinalIgnoreCase))
            {
                CliRuntimeLog.Info("extract", $"Selected bitmap subtitle track codec={selected.CodecName}. Enter VOBSub render + OCR branch.");
                return await ExtractVobSubBitmapWithOcrAsync(input, output, selected, preferredLanguage);
            }

            CliRuntimeLog.Info("extract", $"Selected bitmap subtitle track codec={selected.CodecName}. Enter PGS extraction + OCR branch.");
            return await ExtractBitmapSubtitleWithOcrAsync(input, output, selected, preferredLanguage);
        }

        var args = $"-nostdin -y -i {QuoteArg(input)} -map 0:s:{selected.SubtitleOrder} -f srt {QuoteArg(output)}";
        CliRuntimeLog.Info("extract", $"Selected subtitle track order={selected.SubtitleOrder} language={selected.Language}");
        CliRuntimeLog.Info("extract", $"Running ffmpeg: {QuoteArg(ffmpeg)} {args}");
        await RunProcessAsync(ffmpeg, args);
        CliRuntimeLog.Info("extract", "ffmpeg extraction completed.");

        return new ExtractionResult(input, output, selected.Language, "ffmpeg-extract");
    }

    public async Task<List<SubtitleCue>> LoadSrtAsync(string path)
    {
        CliRuntimeLog.Info("srt", $"Loading SRT: {path}");
        var content = await File.ReadAllTextAsync(path, Encoding.UTF8);
        var parsed = SrtSerializer.Parse(content);
        CliRuntimeLog.Info("srt", $"SRT loaded. chars={content.Length} cues={parsed.Count}");
        return parsed;
    }

    public async Task SaveSrtAsync(string path, List<SubtitleCue> cues)
    {
        CliRuntimeLog.Info("srt", $"Saving SRT: {path} cues={cues.Count}");
        var text = SrtSerializer.Serialize(cues);
        await File.WriteAllTextAsync(path, text, Encoding.UTF8);
        CliRuntimeLog.Info("srt", $"SRT saved. chars={text.Length}");
    }

    public async Task<string> MuxSubtitleIntoVideoAsync(string inputMedia, string subtitlePath, string outputMedia, string language)
    {
        if (Path.GetExtension(inputMedia).Equals(".srt", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException("Mux requires a media input file. Received subtitle file as input.");
        }

        if (!File.Exists(subtitlePath))
        {
            throw new InvalidOperationException($"Subtitle file for mux not found: {subtitlePath}");
        }

        var tracks = await ProbeWithFfprobeAsync(inputMedia);
        var newSubtitleIndex = tracks.Count;
        var normalizedLanguage = NormalizeLanguageToken(language);
        var subtitleCodec = ResolveSubtitleCodecForContainer(outputMedia);
        var ffmpeg = ResolveExecutable("ffmpeg");

        var args = $"-nostdin -y -i {QuoteArg(inputMedia)} -i {QuoteArg(subtitlePath)} -map 0 -map 1:0 -c copy -c:s {subtitleCodec} -metadata:s:s:{newSubtitleIndex} language={normalizedLanguage} -metadata:s:s:{newSubtitleIndex} title={QuoteArg($"AI {normalizedLanguage} subtitle")} {QuoteArg(outputMedia)}";
        CliRuntimeLog.Info("mux", $"Running ffmpeg mux: {QuoteArg(ffmpeg)} {args}");
        await RunProcessAsync(ffmpeg, args);
        return outputMedia;
    }

    private static string ResolveSubtitleCodecForContainer(string outputMedia)
    {
        var ext = Path.GetExtension(outputMedia).ToLowerInvariant();
        return ext is ".mp4" or ".m4v" or ".mov" ? "mov_text" : "srt";
    }

    private static string NormalizeLanguageToken(string? language)
    {
        if (string.IsNullOrWhiteSpace(language))
        {
            return "und";
        }

        var token = language.Trim().ToLowerInvariant();
        return token.All(c => char.IsLetterOrDigit(c) || c == '-' || c == '_') ? token : "und";
    }

    private static string QuoteArg(string value)
    {
        var safe = value.Replace("\"", "\\\"", StringComparison.Ordinal);
        return $"\"{safe}\"";
    }

    private static SubtitleTrack? SelectBestTrack(List<SubtitleTrack> tracks, string preferredLanguage)
    {
        var exact = tracks.FirstOrDefault(x => x.Language.Equals(preferredLanguage, StringComparison.OrdinalIgnoreCase));
        if (exact is not null)
        {
            return exact;
        }

        var english = tracks.FirstOrDefault(x => x.Language.Equals("en", StringComparison.OrdinalIgnoreCase)
            || x.Language.Equals("eng", StringComparison.OrdinalIgnoreCase));
        if (english is not null)
        {
            return english;
        }

        return tracks.FirstOrDefault();
    }

    private static async Task<List<SubtitleTrack>> ProbeWithFfprobeAsync(string input)
    {
        using var scope = CliRuntimeLog.BeginScope("ffprobe", $"Probe subtitle streams from media: {input}");
        await FfmpegBootstrap.EnsureAsync();

        var ffprobe = ResolveExecutable("ffprobe");
        var args = $"-v error -select_streams s -show_entries stream=index,codec_name:stream_tags=language,title -of json {QuoteArg(input)}";
        CliRuntimeLog.Info("ffprobe", $"Running ffprobe: {QuoteArg(ffprobe)} {args}");
        var output = await RunProcessAsync(ffprobe, args);

        using var doc = JsonDocument.Parse(output);
        if (!doc.RootElement.TryGetProperty("streams", out var streams))
        {
            return new List<SubtitleTrack>();
        }

        var tracks = new List<SubtitleTrack>();
        var i = 0;
        foreach (var item in streams.EnumerateArray())
        {
            var index = item.TryGetProperty("index", out var idxEl) ? idxEl.GetInt32() : i;
            var language = "und";
            var title = "";
            var codecName = item.TryGetProperty("codec_name", out var codecEl)
                ? codecEl.GetString() ?? "unknown"
                : "unknown";

            if (item.TryGetProperty("tags", out var tags))
            {
                if (tags.TryGetProperty("language", out var langEl))
                {
                    language = langEl.GetString() ?? "und";
                }

                if (tags.TryGetProperty("title", out var titleEl))
                {
                    title = titleEl.GetString() ?? "";
                }
            }

            tracks.Add(new SubtitleTrack(index, i, language, title, codecName));
            i++;
        }

        CliRuntimeLog.Info("ffprobe", $"ffprobe parse completed. streamCount={tracks.Count}");

        return tracks;
    }

    private static async Task<TimeSpan> ProbeMediaDurationWithFfprobeAsync(string input)
    {
        using var scope = CliRuntimeLog.BeginScope("ffprobe", $"Probe media duration: {input}");
        await FfmpegBootstrap.EnsureAsync();

        var ffprobe = ResolveExecutable("ffprobe");
        var args = $"-v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 {QuoteArg(input)}";
        CliRuntimeLog.Info("ffprobe", $"Running ffprobe: {QuoteArg(ffprobe)} {args}");
        var output = await RunProcessAsync(ffprobe, args);
        var text = output.Trim();

        if (!double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var seconds)
            || double.IsNaN(seconds)
            || double.IsInfinity(seconds)
            || seconds < 0)
        {
            throw new InvalidOperationException($"ffprobe did not return a valid media duration. output={text}");
        }

        return TimeSpan.FromSeconds(seconds);
    }

    private async Task<ExtractionResult> ExtractBitmapSubtitleWithOcrAsync(
        string input,
        string output,
        SubtitleTrack selected,
        string preferredLanguage)
    {
        var ffmpeg = ResolveExecutable("ffmpeg");

        var artifactRoot = RuntimePathPolicy.GetIntermediateDirectory("pgs");
        var jobId = $"{Path.GetFileNameWithoutExtension(input)}.{DateTimeOffset.UtcNow:yyyyMMdd_HHmmss}.{Guid.NewGuid():N}";
        var jobDir = Path.Combine(artifactRoot, SanitizePathSegment(jobId));
        var pngDir = Path.Combine(jobDir, "png");
        Directory.CreateDirectory(pngDir);

        var supPath = Path.Combine(jobDir, "subtitle.sup");
        var timelinePath = Path.Combine(jobDir, "timeline.json");
        var manifestPath = Path.Combine(jobDir, "manifest.json");

        var extractSupArgs = $"-nostdin -y -i {QuoteArg(input)} -map 0:s:{selected.SubtitleOrder} -c:s copy {QuoteArg(supPath)}";
        CliRuntimeLog.Info("extract", $"Running ffmpeg SUP export: {QuoteArg(ffmpeg)} {extractSupArgs}");
        await RunProcessAsync(ffmpeg, extractSupArgs);

        var decoded = PgsSupDecoder.DecodeToPngFrames(supPath, pngDir);
        var timeline = decoded
            .Select((x, i) => new PgsTimelineEntry(i + 1, x.ImagePath, x.Start, x.End))
            .ToList();

        await File.WriteAllTextAsync(
            timelinePath,
            JsonSerializer.Serialize(timeline, AppJsonContext.Default.ListPgsTimelineEntry),
            Encoding.UTF8);
        var manifest = new PgsArtifactManifest(
            input,
            output,
            selected.Language,
            preferredLanguage,
            selected.SubtitleOrder,
            selected.CodecName,
            supPath,
            pngDir,
            timelinePath,
            decoded.Count,
            timeline.Count);
        await File.WriteAllTextAsync(
            manifestPath,
            JsonSerializer.Serialize(manifest, AppJsonContext.Default.PgsArtifactManifest),
            Encoding.UTF8);

        CliRuntimeLog.Info("extract", $"PGS artifacts ready. sup={supPath} pngCount={decoded.Count} timelineCount={timeline.Count}");

        if (_modeContext == ModeContext.Cli)
        {
            // R5: real endpoint health check before routing OCR traffic.
            var pgsOcrSettings = ResolveBitmapOcrSettings();
            await LlmEndpointHealth.EnsureOcrEndpointHealthyAsync(pgsOcrSettings.Endpoint, pgsOcrSettings.Model);
        }

        var cues = await BuildOcrCuesAsync(timeline);
        if (cues.Count == 0)
        {
            throw new InvalidOperationException(
                $"PGS extraction completed but OCR produced no subtitle cues. Artifacts: {jobDir}");
        }

        await SaveSrtAsync(output, cues);
        CliRuntimeLog.Info("extract", $"PGS OCR SRT created. cues={cues.Count} output={output}");

        return new ExtractionResult(
            input,
            output,
            selected.Language,
            "pgs-extract-png-timeline-ocr",
            jobDir,
            manifestPath);
    }

    private async Task<ExtractionResult> ExtractVobSubBitmapWithOcrAsync(
        string input,
        string output,
        SubtitleTrack track,
        string preferredLanguage)
    {
        var ffmpeg = ResolveExecutable("ffmpeg");

        var artifactRoot = RuntimePathPolicy.GetIntermediateDirectory("vobsub");
        var jobId = $"{Path.GetFileNameWithoutExtension(input)}.{DateTimeOffset.UtcNow:yyyyMMdd_HHmmss}.{Guid.NewGuid():N}";
        var jobDir = Path.Combine(artifactRoot, SanitizePathSegment(jobId));
        var framesDir = Path.Combine(jobDir, "frames");
        Directory.CreateDirectory(framesDir);

        var timelinePath = Path.Combine(jobDir, "timeline.json");
        var manifestPath = Path.Combine(jobDir, "manifest.json");

        // R2: cue timing comes from ffprobe packets; never re-timed, merged, or split.
        var packets = await ProbeSubtitlePacketTimelineAsync(input, track.SubtitleOrder);
        if (packets.Count == 0)
        {
            throw new InvalidOperationException(
                $"VOBSub extraction found no subtitle packets on stream order {track.SubtitleOrder}. Artifacts: {jobDir}");
        }

        CliRuntimeLog.Info(
            "extract",
            $"VOBSub packet timeline probed. packets={packets.Count} firstStart={packets[0].Start:F3}s lastEnd={(packets[^1].Start + packets[^1].Duration):F3}s");

        // Dump raw subunit packets (each Matroska dvd_subtitle packet is one VOBSub subunit).
        var rawDataPath = Path.Combine(jobDir, "subunits.bin");
        var dumpArgs = $"-nostdin -hide_banner -y -i {QuoteArg(input)} -map 0:s:{track.SubtitleOrder} -c copy -f data {QuoteArg(rawDataPath)}";
        CliRuntimeLog.Info("extract", $"Running ffmpeg VOBSub subunit dump: {QuoteArg(ffmpeg)} {dumpArgs}");
        await RunProcessAsync(ffmpeg, dumpArgs);
        var rawData = await File.ReadAllBytesAsync(rawDataPath);

        var expectedRawSize = packets.Sum(x => (long)x.Size);
        if (rawData.Length != expectedRawSize)
        {
            throw new InvalidOperationException(
                $"VOBSub subunit dump size mismatch. expected={expectedRawSize} actual={rawData.Length}. Artifacts: {jobDir}");
        }

        // Decode each subunit to PNG natively. libass (ffmpeg `subtitles` filter) rejects
        // bitmap subtitle streams, so no render-based route is usable for VOBSub.
        var decoder = new VobSubDecoderState();
        var packetTimeline = new List<PgsTimelineEntry>(packets.Count);
        var packetToUniqueIndex = new int[packets.Count];
        var hashToUniqueIndex = new Dictionary<string, int>(StringComparer.Ordinal);
        var uniqueFramePaths = new List<string>();
        var rawOffset = 0;

        for (var i = 0; i < packets.Count; i++)
        {
            var packet = rawData.AsSpan(rawOffset, packets[i].Size);
            rawOffset += packets[i].Size;

            var image = VobSubDecoder.Decode(packet, decoder);
            if (image is null || image.Width <= 0 || image.Height <= 1)
            {
                throw new InvalidOperationException(
                    $"VOBSub subunit {i + 1}/{packets.Count} failed to decode to a bitmap. "
                    + $"Refusing to write a misaligned or incomplete SRT. Evidence artifacts: {jobDir}");
            }

            var framePath = Path.Combine(framesDir, $"f{i + 1:D5}.png");
            using (var frame = Image.LoadPixelData<Rgba32>(image.Pixels, image.Width, image.Height))
            {
                frame.SaveAsPng(framePath);
            }

            var hashKey = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(framePath)));
            if (!hashToUniqueIndex.TryGetValue(hashKey, out var uniqueIndex))
            {
                uniqueIndex = uniqueFramePaths.Count;
                hashToUniqueIndex[hashKey] = uniqueIndex;
                uniqueFramePaths.Add(framePath);
            }

            packetToUniqueIndex[i] = uniqueIndex;
            packetTimeline.Add(new PgsTimelineEntry(
                i + 1,
                framePath,
                TimeSpan.FromSeconds(packets[i].Start),
                TimeSpan.FromSeconds(packets[i].Start + Math.Max(packets[i].Duration, 0))));
        }

        CliRuntimeLog.Info(
            "extract",
            $"VOBSub subunits decoded to PNG. packets={packets.Count} uniqueImages={uniqueFramePaths.Count}");

        await File.WriteAllTextAsync(
            timelinePath,
            JsonSerializer.Serialize(packetTimeline, AppJsonContext.Default.ListPgsTimelineEntry),
            Encoding.UTF8);

        var ocrSettings = ResolveBitmapOcrSettings();
        var uniqueTexts = new string?[uniqueFramePaths.Count];

        if (_modeContext == ModeContext.Cli)
        {
            // R5: real endpoint health check before routing OCR traffic.
            await LlmEndpointHealth.EnsureOcrEndpointHealthyAsync(ocrSettings.Endpoint, ocrSettings.Model);
            uniqueTexts = await RunVobSubBatchOcrAsync(uniqueFramePaths, ocrSettings);
        }
        else
        {
            var retryCount = ResolveLlmRetryCount();
            for (var u = 0; u < uniqueFramePaths.Count; u++)
            {
                uniqueTexts[u] = await RunBitmapOcrSamplingWithRetryAsync(uniqueFramePaths[u], ocrSettings.Model, retryCount);
            }
        }

        // R2/R3: one cue per packet, monotonic timeline, never a misaligned or partial SRT.
        var cues = new List<SubtitleCue>(packets.Count);
        for (var i = 0; i < packets.Count; i++)
        {
            var cleaned = NormalizeOcrText(uniqueTexts[packetToUniqueIndex[i]] ?? string.Empty);
            if (cleaned.Length == 0)
            {
                throw new InvalidOperationException(
                    $"VOBSub OCR produced empty text for packet {i + 1}/{packets.Count} (frame {packetTimeline[i].ImagePath}). "
                    + $"Refusing to write a misaligned or incomplete SRT. Evidence artifacts: {jobDir}");
            }

            var start = TimeSpan.FromSeconds(packets[i].Start);
            var end = packets[i].Duration > 0
                ? start + TimeSpan.FromSeconds(packets[i].Duration)
                : i + 1 < packets.Count
                    ? TimeSpan.FromSeconds(packets[i + 1].Start)
                    : start + TimeSpan.FromSeconds(2);
            if (i + 1 < packets.Count && end > TimeSpan.FromSeconds(packets[i + 1].Start))
            {
                end = TimeSpan.FromSeconds(packets[i + 1].Start);
            }

            if (end < start)
            {
                end = start;
            }

            cues.Add(new SubtitleCue(i + 1, start, end, SplitCueLines(cleaned)));
        }

        var manifest = new VobSubArtifactManifest(
            input,
            output,
            track.Language,
            preferredLanguage,
            track.SubtitleOrder,
            track.CodecName,
            framesDir,
            timelinePath,
            packets.Count,
            packets.Count,
            uniqueFramePaths.Count);
        await File.WriteAllTextAsync(
            manifestPath,
            JsonSerializer.Serialize(manifest, AppJsonContext.Default.VobSubArtifactManifest),
            Encoding.UTF8);

        await SaveSrtAsync(output, cues);
        CliRuntimeLog.Info(
            "extract",
            $"VOBSub OCR SRT created. cues={cues.Count} uniqueImages={uniqueFramePaths.Count} output={output}");

        return new ExtractionResult(
            input,
            output,
            track.Language,
            "vobsub-decode-png-timeline-ocr",
            jobDir,
            manifestPath);
    }

    private sealed record VobSubPacket(double Start, double Duration, int Size);

    private static async Task<List<VobSubPacket>> ProbeSubtitlePacketTimelineAsync(string input, int subtitleOrder)
    {
        using var scope = CliRuntimeLog.BeginScope("ffprobe", $"Probe VOBSub packet timeline: stream s:{subtitleOrder}");
        await FfmpegBootstrap.EnsureAsync();

        var ffprobe = ResolveExecutable("ffprobe");
        var args = $"-v error -select_streams s:{subtitleOrder} -show_entries packet=pts_time,duration_time,size -of csv=p=0 {QuoteArg(input)}";
        CliRuntimeLog.Info("ffprobe", $"Running ffprobe: {QuoteArg(ffprobe)} {args}");
        var output = await RunProcessAsync(ffprobe, args);

        var packets = new List<VobSubPacket>();
        foreach (var rawLine in output.Split('\n'))
        {
            var line = rawLine.Trim();
            if (line.Length == 0)
            {
                continue;
            }

            var parts = line.Split(',');
            if (!TryParseInvariantDouble(parts[0], out var pts)
                || double.IsNaN(pts)
                || double.IsInfinity(pts))
            {
                continue;
            }

            var duration = parts.Length > 1
                && TryParseInvariantDouble(parts[1], out var parsedDuration)
                && parsedDuration > 0
                    ? parsedDuration
                    : 0d;
            var size = parts.Length > 2
                && int.TryParse(parts[2].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsedSize)
                && parsedSize > 0
                    ? parsedSize
                    : 0;
            packets.Add(new VobSubPacket(Math.Max(pts, 0), duration, size));
        }

        packets.Sort((a, b) => a.Start.CompareTo(b.Start));
        CliRuntimeLog.Info("ffprobe", $"VOBSub packet timeline parsed. packets={packets.Count}");
        return packets;
    }

    private static bool TryParseInvariantDouble(string value, out double result)
        => double.TryParse(value.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out result);

    private async Task<string?[]> RunVobSubBatchOcrAsync(IReadOnlyList<string> uniqueFramePaths, BitmapOcrSettings settings)
    {
        var batchSize = ResolveBitmapOcrBatchSize();
        var retryCount = ResolveLlmRetryCount();
        var parallelism = ResolveGlobalLlmParallelism();
        var results = new string?[uniqueFramePaths.Count];

        var batches = new List<List<int>>();
        for (var start = 0; start < uniqueFramePaths.Count; start += batchSize)
        {
            batches.Add(Enumerable.Range(start, Math.Min(batchSize, uniqueFramePaths.Count - start)).ToList());
        }

        CliRuntimeLog.Info("extract", $"VOBSub OCR batches={batches.Count} batchSize={batchSize} retryCount={retryCount} parallelism={parallelism}");

        using var limiter = new SemaphoreSlim(parallelism);
        var tasks = batches.Select(async batch =>
        {
            await limiter.WaitAsync();
            try
            {
                var paths = batch.Select(x => uniqueFramePaths[x]).ToList();
                var texts = await RunBitmapOcrBatchWithRetryAsync(paths, settings, retryCount);
                for (var i = 0; i < batch.Count; i++)
                {
                    results[batch[i]] = texts[i];
                }
            }
            finally
            {
                limiter.Release();
            }
        }).ToList();
        await Task.WhenAll(tasks);

        return results;
    }

    private static async Task<string[]> RunBitmapOcrBatchWithRetryAsync(
        IReadOnlyList<string> imagePaths,
        BitmapOcrSettings settings,
        int retryCount)
    {
        var expected = imagePaths.Count;
        var correctionHint = string.Empty;
        Exception? lastError = null;

        for (var attempt = 1; attempt <= retryCount; attempt++)
        {
            try
            {
                CliRuntimeLog.Info(
                    "extract",
                    $"Bitmap OCR batch request attempt {attempt}/{retryCount}. images={expected} model={settings.Model} endpoint={settings.Endpoint}");
                var payload = BuildBitmapOcrBatchPayload(settings.Model, imagePaths, correctionHint);
                using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(settings.TimeoutSeconds));
                using var request = new HttpRequestMessage(HttpMethod.Post, settings.Endpoint)
                {
                    Content = new StringContent(payload, Encoding.UTF8, "application/json")
                };

                using var response = await BitmapOcrHttp.SendAsync(request, cts.Token);
                var body = await response.Content.ReadAsStringAsync(cts.Token);
                if (!response.IsSuccessStatusCode)
                {
                    if (LooksLikeMultimodalNotSupported(body))
                    {
                        throw new InvalidOperationException(
                            "Bitmap OCR requires a multimodal-capable model/endpoint. "
                            + "Set LLM_ENDPOINT to an OpenAI-compatible chat-completions endpoint with image support, "
                            + "and set LLM_MODEL to a vision-capable model.");
                    }

                    throw new InvalidOperationException(
                        $"Bitmap OCR HTTP error. status={(int)response.StatusCode} attempt={attempt} body={TruncateForLog(body, 600)}");
                }

                var responseText = ExtractBitmapOcrText(body);
                if (TryParseNumberedOcrBlocks(responseText, expected, out var texts, out var reason))
                {
                    return texts;
                }

                correctionHint =
                    $"Your previous response was invalid: {reason}. "
                    + $"You must return exactly {expected} numbered blocks, one per image, in order [1]..[{expected}].";
                CliRuntimeLog.Warn("extract", $"Bitmap OCR batch count validation failed. attempt={attempt} reason={reason}");
            }
            catch (Exception ex)
            {
                lastError = ex;
                CliRuntimeLog.Warn("extract", $"Bitmap OCR batch attempt failed. attempt={attempt} error={ex.Message}");
            }
        }

        throw new InvalidOperationException(
            $"Bitmap OCR batch failed after {retryCount} attempt(s) and never produced a validated {expected}-block response. "
            + "No SRT was written. Last error: " + (lastError?.Message ?? "count validation failure"),
            lastError);
    }

    private static string BuildBitmapOcrBatchPayload(string model, IReadOnlyList<string> imagePaths, string correctionHint)
    {
        var content = new JsonArray
        {
            new JsonObject
            {
                ["type"] = "text",
                ["text"] = BuildBitmapOcrBatchInstruction(imagePaths.Count, correctionHint)
            }
        };

        foreach (var imagePath in imagePaths)
        {
            var imageBytes = File.ReadAllBytes(imagePath);
            content.Add(new JsonObject
            {
                ["type"] = "image_url",
                ["image_url"] = new JsonObject
                {
                    ["url"] = $"data:image/png;base64,{Convert.ToBase64String(imageBytes)}"
                }
            });
        }

        var payload = new JsonObject
        {
            ["model"] = model,
            ["temperature"] = 0.0,
            ["messages"] = new JsonArray(
                new JsonObject
                {
                    ["role"] = "user",
                    ["content"] = content
                })
        };

        return JsonSerializer.Serialize(payload, AppJsonContext.Default.JsonObject);
    }

    private static string BuildBitmapOcrBatchInstruction(int imageCount, string correctionHint)
    {
        var builder = new StringBuilder();
        builder.Append("These are ")
            .Append(imageCount)
            .Append(" bitmap subtitle frames extracted from a DVD subtitle track, numbered 1 to ")
            .Append(imageCount)
            .Append(" in the order provided.\n")
            .Append("For EACH image, read and output only the subtitle text that is actually visible in that image. ")
            .Append("Never invent, complete, translate, or guess text that is not visible.\n")
            .Append("Output format, exactly one numbered block per image, in order:\n")
            .Append("[1]\n")
            .Append("<text visible in image 1>\n")
            .Append("[2]\n")
            .Append("<text visible in image 2>\n");
        if (!string.IsNullOrWhiteSpace(correctionHint))
        {
            builder.Append('\n').Append(correctionHint);
        }

        return builder.ToString();
    }

    private static bool TryParseNumberedOcrBlocks(string responseText, int expected, out string[] texts, out string reason)
    {
        texts = Array.Empty<string>();
        var safeText = responseText ?? string.Empty;
        var markers = Regex.Matches(safeText, @"(?m)^[ \t]*\[(\d+)\][ \t]*");
        if (markers.Count == 0)
        {
            reason = "no numbered blocks like [1] were found in the response";
            return false;
        }

        var parsed = new string?[expected];
        for (var i = 0; i < markers.Count; i++)
        {
            if (!int.TryParse(markers[i].Groups[1].Value, NumberStyles.Integer, CultureInfo.InvariantCulture, out var index)
                || index < 1
                || index > expected)
            {
                continue;
            }

            var blockStart = markers[i].Index + markers[i].Length;
            var blockEnd = i + 1 < markers.Count ? markers[i + 1].Index : safeText.Length;
            var blockText = safeText[blockStart..blockEnd].Trim();
            parsed[index - 1] ??= blockText;
        }

        var missing = Enumerable.Range(1, expected).Where(x => parsed[x - 1] is null).ToList();
        if (missing.Count > 0)
        {
            reason = $"blocks for image numbers [{string.Join(", ", missing)}] are missing";
            return false;
        }

        texts = parsed.Select(x => x ?? string.Empty).ToArray();
        reason = string.Empty;
        return true;
    }

    private static async Task<string> RunBitmapOcrSamplingWithRetryAsync(string imagePath, string model, int retryCount)
    {
        var server = McpSamplingRuntimeContext.CurrentServer;
        if (server is null)
        {
            throw new InvalidOperationException(
                "MCP bitmap OCR requires sampling server scope, but current MCP server is unavailable.");
        }

        var imageBytes = await File.ReadAllBytesAsync(imagePath);
        var base64 = Convert.ToBase64String(imageBytes);

        Exception? lastError = null;
        for (var attempt = 1; attempt <= retryCount; attempt++)
        {
            try
            {
                var request = new CreateMessageRequestParams
                {
                    MaxTokens = 512,
                    Temperature = 0,
                    Messages =
                    [
                        new SamplingMessage
                        {
                            Role = Role.User,
                            Content =
                            [
                                new TextContentBlock
                                {
                                    Text = "Read and output only the subtitle text that is actually visible in the attached image. "
                                        + "Never invent, complete, translate, or guess text that is not visible. "
                                        + "If no subtitle text is visible, output exactly (empty)."
                                },
                                new ImageContentBlock
                                {
                                    Data = imageBytes,
                                    MimeType = "image/png"
                                }
                            ]
                        }
                    ],
                    ModelPreferences = string.IsNullOrWhiteSpace(model)
                        ? null
                        : new ModelPreferences
                        {
                            Hints =
                            [
                                new ModelHint { Name = model }
                            ]
                        }
                };

                var sampled = await server.SampleAsync(request);
                var sampledText = string.Join(
                    "\n",
                    sampled.Content
                        .OfType<TextContentBlock>()
                        .Select(x => x.Text)
                        .Where(x => !string.IsNullOrWhiteSpace(x)));

                var cleaned = NormalizeOcrText(sampledText);
                if (cleaned.Length == 0 || cleaned.Equals("(empty)", StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException($"Bitmap OCR sampling returned empty text for {imagePath}.");
                }

                return cleaned;
            }
            catch (Exception ex)
            {
                lastError = ex;
                CliRuntimeLog.Warn("extract", $"Bitmap OCR sampling attempt failed. attempt={attempt} error={ex.Message}");
            }
        }

        throw new InvalidOperationException(
            $"Bitmap OCR sampling failed after {retryCount} attempt(s) for {imagePath}. No SRT was written.",
            lastError);
    }

    private static int ResolveBitmapOcrBatchSize()
    {
        var raw = ResolveBitmapOcrEnvValue("BATCH_SIZE");
        if (string.IsNullOrWhiteSpace(raw)
            || !int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsed)
            || parsed <= 0)
        {
            return 8;
        }

        return Math.Clamp(parsed, 1, 20);
    }

    private static int ResolveLlmRetryCount()
    {
        var overrideCount = LlmRuntimeOverrides.GetRetryCountOverride();
        if (overrideCount is > 0)
        {
            return Math.Clamp(overrideCount.Value, 1, 20);
        }

        var raw = Environment.GetEnvironmentVariable("LLM_RETRY_COUNT");
        if (!string.IsNullOrWhiteSpace(raw)
            && int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsed)
            && parsed > 0)
        {
            return Math.Clamp(parsed, 1, 20);
        }

        return 3;
    }

    private static string? ResolveBitmapOcrEnvValue(string suffix)
    {
        var primary = Environment.GetEnvironmentVariable($"SUBTITLEEXTRACTSLATOR_BITMAP_OCR_{suffix}");
        if (!string.IsNullOrWhiteSpace(primary))
        {
            return primary;
        }

        return Environment.GetEnvironmentVariable($"SUBTITLEEXTRACTSLATOR_PGS_OCR_{suffix}");
    }

    private async Task<List<SubtitleCue>> BuildOcrCuesAsync(List<PgsTimelineEntry> timeline)
    {
        if (timeline.Count == 0)
        {
            return new List<SubtitleCue>();
        }

        var ocrSettings = ResolveBitmapOcrSettings();
        var maxCues = ResolveMaxPgsOcrCues();
        var source = timeline.Take(maxCues).ToList();
        if (timeline.Count > source.Count)
        {
            CliRuntimeLog.Warn("extract", $"PGS cue count capped for OCR. total={timeline.Count} cap={source.Count}");
        }

        var parallelism = ResolveGlobalLlmParallelism();
        CliRuntimeLog.Info("extract", $"PGS OCR parallelism={parallelism}");

        var texts = new string?[source.Count];
        using var limiter = new SemaphoreSlim(parallelism);
        var tasks = source.Select((item, index) => ProcessOcrAtIndexAsync(item, index)).ToList();
        await Task.WhenAll(tasks);

        var cues = new List<SubtitleCue>(source.Count);
        for (var i = 0; i < source.Count; i++)
        {
            var cleaned = NormalizeOcrText(texts[i] ?? string.Empty);
            if (string.IsNullOrWhiteSpace(cleaned))
            {
                continue;
            }

            cues.Add(new SubtitleCue(
                cues.Count + 1,
                source[i].Start,
                source[i].End,
                SplitCueLines(cleaned)));
        }

        return cues;

        async Task ProcessOcrAtIndexAsync(PgsTimelineEntry item, int index)
        {
            await limiter.WaitAsync();
            try
            {
                texts[index] = await RunBitmapOcrAsync(item.ImagePath, ocrSettings, _modeContext);
            }
            finally
            {
                limiter.Release();
            }
        }
    }

    private static int ResolveGlobalLlmParallelism()
    {
        var raw = Environment.GetEnvironmentVariable("SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM");
        if (string.IsNullOrWhiteSpace(raw))
        {
            return 4;
        }

        if (!int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsed))
        {
            return 4;
        }

        return Math.Clamp(parsed, 1, 32);
    }

    private static BitmapOcrSettings ResolveBitmapOcrSettings()
    {
        var endpoint = Environment.GetEnvironmentVariable("LLM_ENDPOINT");
        if (string.IsNullOrWhiteSpace(endpoint))
        {
            endpoint = ResolveBitmapOcrEnvValue("ENDPOINT");
        }

        if (string.IsNullOrWhiteSpace(endpoint))
        {
            endpoint = "http://localhost:1234/v1/chat/completions";
        }

        var model = Environment.GetEnvironmentVariable("LLM_MODEL");
        if (string.IsNullOrWhiteSpace(model))
        {
            model = ResolveBitmapOcrEnvValue("MODEL");
        }

        if (string.IsNullOrWhiteSpace(model))
        {
            model = "qwen3.5-9b-uncensored-hauhaucs-aggressive";
        }

        var timeoutRaw = ResolveBitmapOcrEnvValue("TIMEOUT_SECONDS");
        var timeoutSeconds = 120;
        if (!string.IsNullOrWhiteSpace(timeoutRaw)
            && int.TryParse(timeoutRaw, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsedTimeout)
            && parsedTimeout > 0)
        {
            timeoutSeconds = Math.Clamp(parsedTimeout, 5, 600);
        }

        return new BitmapOcrSettings(endpoint.Trim(), model.Trim(), timeoutSeconds);
    }

    private async Task<string> RunBitmapOcrAsync(string imagePath, BitmapOcrSettings settings, ModeContext modeContext)
    {
        if (modeContext == ModeContext.Mcp)
        {
            return await RunBitmapOcrWithSamplingAsync(imagePath, settings.Model);
        }

        return await RunBitmapOcrWithHttpAsync(imagePath, settings);
    }

    private static async Task<string> RunBitmapOcrWithHttpAsync(string imagePath, BitmapOcrSettings settings)
    {
        var imageBytes = await File.ReadAllBytesAsync(imagePath);
        var imageDataUri = $"data:image/png;base64,{Convert.ToBase64String(imageBytes)}";
        var configuredReasoning = Environment.GetEnvironmentVariable("LLM_REASONING");
        if (!string.IsNullOrWhiteSpace(configuredReasoning))
        {
            CliRuntimeLog.Info(
                "extract",
                $"Bitmap OCR ignores LLM_REASONING={configuredReasoning}. Using fixed fallback: off -> low -> unset.");
        }

        var reasoningModes = new string?[] { "off", "low", null };
        Exception? lastError = null;

        foreach (var reasoningMode in reasoningModes)
        {
            try
            {
                CliRuntimeLog.Info(
                    "extract",
                    $"Bitmap OCR request. model={settings.Model} endpoint={settings.Endpoint} reasoning={(reasoningMode ?? "unset")}");
                var payload = BuildBitmapOcrPayload(settings.Model, imageDataUri, reasoningMode);
                using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(settings.TimeoutSeconds));
                using var request = new HttpRequestMessage(HttpMethod.Post, settings.Endpoint)
                {
                    Content = new StringContent(payload, Encoding.UTF8, "application/json")
                };

                using var response = await BitmapOcrHttp.SendAsync(request, cts.Token);
                var body = await response.Content.ReadAsStringAsync(cts.Token);
                if (!response.IsSuccessStatusCode)
                {
                    if (LooksLikeMultimodalNotSupported(body))
                    {
                        throw new InvalidOperationException(
                            "Bitmap OCR requires a multimodal-capable model/endpoint. "
                            + "Set LLM_ENDPOINT to an OpenAI-compatible chat-completions endpoint with image support, "
                            + "and set LLM_MODEL to a vision-capable model.");
                    }

                    throw new InvalidOperationException(
                        $"Bitmap OCR HTTP error. status={(int)response.StatusCode} reasoning={(reasoningMode ?? "unset")} body={TruncateForLog(body, 600)}");
                }

                return ExtractBitmapOcrText(body);
            }
            catch (Exception ex)
            {
                lastError = ex;
                if (reasoningMode is not null)
                {
                    CliRuntimeLog.Warn("extract", $"Bitmap OCR reasoning fallback. mode={reasoningMode} failed: {ex.Message}");
                    continue;
                }

                throw new InvalidOperationException("Bitmap OCR failed after reasoning fallback attempts.", ex);
            }
        }

        throw new InvalidOperationException("Bitmap OCR failed before any request was completed.", lastError);
    }

    private static async Task<string> RunBitmapOcrWithSamplingAsync(string imagePath, string model)
    {
        var server = McpSamplingRuntimeContext.CurrentServer;
        if (server is null)
        {
            throw new InvalidOperationException(
                "MCP bitmap OCR requires sampling server scope, but current MCP server is unavailable.");
        }

        var imageBytes = await File.ReadAllBytesAsync(imagePath);
        var imageDataUri = $"data:image/png;base64,{Convert.ToBase64String(imageBytes)}";
        var prompt = "Extract subtitle text from this image data URI. Return text only.\n"
            + imageDataUri;

        var request = new CreateMessageRequestParams
        {
            MaxTokens = 512,
            Temperature = 0,
            Messages =
            [
                new SamplingMessage
                {
                    Role = Role.User,
                    Content =
                    [
                        new TextContentBlock { Text = prompt }
                    ]
                }
            ],
            ModelPreferences = string.IsNullOrWhiteSpace(model)
                ? null
                : new ModelPreferences
                {
                    Hints =
                    [
                        new ModelHint { Name = model }
                    ]
                }
        };

        var sampled = await server.SampleAsync(request);
        var sampledText = string.Join(
            "\n",
            sampled.Content
                .OfType<TextContentBlock>()
                .Select(x => x.Text)
                .Where(x => !string.IsNullOrWhiteSpace(x)));
        return sampledText;
    }

    private static string BuildBitmapOcrPayload(string model, string imageDataUri, string? reasoningMode)
    {
        var messageContent = new JsonArray(
            new JsonObject
            {
                ["type"] = "text",
                ["text"] = "Extract subtitle text from this image. Return text only."
            },
            new JsonObject
            {
                ["type"] = "image_url",
                ["image_url"] = new JsonObject
                {
                    ["url"] = imageDataUri
                }
            });

        var payload = new JsonObject
        {
            ["model"] = model,
            ["temperature"] = 0.0,
            ["messages"] = new JsonArray(
                new JsonObject
                {
                    ["role"] = "user",
                    ["content"] = messageContent
                })
        };

        if (!string.IsNullOrWhiteSpace(reasoningMode))
        {
            payload["reasoning"] = reasoningMode;
        }

        return JsonSerializer.Serialize(payload, AppJsonContext.Default.JsonObject);
    }

    private static string ExtractBitmapOcrText(string responseBody)
    {
        using var doc = JsonDocument.Parse(responseBody);
        if (!doc.RootElement.TryGetProperty("choices", out var choices)
            || choices.ValueKind != JsonValueKind.Array
            || choices.GetArrayLength() == 0)
        {
            return string.Empty;
        }

        var choice = choices[0];
        if (!choice.TryGetProperty("message", out var message)
            || !message.TryGetProperty("content", out var content))
        {
            return string.Empty;
        }

        if (content.ValueKind == JsonValueKind.String)
        {
            return content.GetString() ?? string.Empty;
        }

        if (content.ValueKind == JsonValueKind.Array)
        {
            var builder = new StringBuilder();
            foreach (var item in content.EnumerateArray())
            {
                if (item.ValueKind == JsonValueKind.Object
                    && item.TryGetProperty("type", out var type)
                    && type.GetString()?.Equals("text", StringComparison.OrdinalIgnoreCase) == true
                    && item.TryGetProperty("text", out var text))
                {
                    if (builder.Length > 0)
                    {
                        builder.Append('\n');
                    }

                    builder.Append(text.GetString() ?? string.Empty);
                }
            }

            return builder.ToString();
        }

        return string.Empty;
    }

    private static string TruncateForLog(string value, int maxLength)
    {
        if (string.IsNullOrEmpty(value) || value.Length <= maxLength)
        {
            return value;
        }

        return value[..maxLength] + "...";
    }

    private static bool LooksLikeMultimodalNotSupported(string? body)
    {
        if (string.IsNullOrWhiteSpace(body))
        {
            return false;
        }

        return body.Contains("image_url", StringComparison.OrdinalIgnoreCase)
            || body.Contains("multimodal", StringComparison.OrdinalIgnoreCase)
            || body.Contains("vision", StringComparison.OrdinalIgnoreCase)
            || body.Contains("unsupported", StringComparison.OrdinalIgnoreCase)
            || body.Contains("Unrecognized key", StringComparison.OrdinalIgnoreCase);
    }

    private sealed record BitmapOcrSettings(string Endpoint, string Model, int TimeoutSeconds);

    private static int ResolveMaxPgsOcrCues()
    {
        var raw = Environment.GetEnvironmentVariable("SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES");
        if (string.IsNullOrWhiteSpace(raw))
        {
            return 160;
        }

        if (!int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsed) || parsed <= 0)
        {
            return 160;
        }

        return Math.Clamp(parsed, 1, 2000);
    }

    private static bool IsBitmapSubtitleCodec(string? codecName)
    {
        if (string.IsNullOrWhiteSpace(codecName))
        {
            return false;
        }

        return codecName.Equals("hdmv_pgs_subtitle", StringComparison.OrdinalIgnoreCase)
            || codecName.Equals("dvd_subtitle", StringComparison.OrdinalIgnoreCase);
    }

    private static string NormalizeOcrText(string value)
    {
        if (string.IsNullOrWhiteSpace(value))
        {
            return string.Empty;
        }

        var text = value.Replace("\r", "\n", StringComparison.Ordinal);
        text = Regex.Replace(text, "\\n{3,}", "\n\n");
        text = Regex.Replace(text, "[ \t]{2,}", " ");
        return text.Trim();
    }

    private static List<string> SplitCueLines(string text)
    {
        return text
            .Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Select(x => x.Trim())
            .Where(x => x.Length > 0)
            .Take(3)
            .DefaultIfEmpty(string.Empty)
            .ToList();
    }

    private static string SanitizePathSegment(string value)
    {
        var invalid = Path.GetInvalidFileNameChars();
        var chars = value.Select(ch => invalid.Contains(ch) ? '-' : ch).ToArray();
        return new string(chars).Trim('-');
    }

    internal sealed record PgsTimelineEntry(int Index, string ImagePath, TimeSpan Start, TimeSpan End);

    private static string InferLanguageFromFileName(string input)
    {
        var name = Path.GetFileNameWithoutExtension(input);
        var parts = name.Split('.', StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length > 1)
        {
            var token = parts[^1];
            if (token.Length is 2 or 3)
            {
                return token.ToLowerInvariant();
            }
        }

        return "und";
    }

    private static void EnsureInputPathExists(string input)
    {
        if (File.Exists(input))
        {
            return;
        }

        var pathHint = string.Empty;
        if (OperatingSystem.IsWindows())
        {
            var root = Path.GetPathRoot(input);
            if (!string.IsNullOrWhiteSpace(root)
                && root.Length >= 2
                && root[1] == ':'
                && char.ToUpperInvariant(root[0]) != 'C')
            {
                pathHint = " If this path is a mapped drive (for example Z:), try using the UNC path (\\\\server\\share\\...) or remap the drive in the current user session.";
            }
        }
        else
        {
            pathHint = " If this path is on a mounted volume/share, confirm the mount is available in the current session and use the absolute POSIX path.";
        }

        throw new InvalidOperationException($"Input file not found: {input}.{pathHint}");
    }

    private static string ResolveExecutable(string name)
    {
        var configuredBin = FfmpegBootstrap.GetConfiguredBinPath();
        var ext = OperatingSystem.IsWindows() ? ".exe" : string.Empty;
        var full = name.EndsWith(ext, StringComparison.OrdinalIgnoreCase) ? name : name + ext;

        if (!string.IsNullOrWhiteSpace(configuredBin))
        {
            var candidate = Path.Combine(configuredBin, full);
            if (File.Exists(candidate))
            {
                return candidate;
            }
        }

        return full;
    }

    private static async Task<string> RunProcessAsync(string fileName, string args)
    {
        using var scope = CliRuntimeLog.BeginScope("process", $"Execute process: {fileName}");
        var psi = new ProcessStartInfo(fileName, args)
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            RedirectStandardInput = true,
            UseShellExecute = false,
            CreateNoWindow = true
        };

        using var process = new Process { StartInfo = psi };
        try
        {
            process.Start();
            process.StandardInput.Close();
        }
        catch (Win32Exception ex) when (ex.NativeErrorCode == 2 || ex.NativeErrorCode == 3)
        {
            throw new InvalidOperationException(BuildMissingDependencyMessage(fileName), ex);
        }

        var stdoutTask = process.StandardOutput.ReadToEndAsync();
        var stderrTask = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();

        var stdout = await stdoutTask;
        var stderr = await stderrTask;

        if (process.ExitCode != 0)
        {
            CliRuntimeLog.Error("process", $"Process failed. exitCode={process.ExitCode}");
            throw new InvalidOperationException($"Process failed ({fileName} {args})\n{stderr}");
        }

        CliRuntimeLog.Info("process", $"Process succeeded. stdoutLen={stdout.Length} stderrLen={stderr.Length}");

        return string.IsNullOrWhiteSpace(stdout) ? stderr : stdout;
    }

    private static string BuildMissingDependencyMessage(string executable)
    {
        var dependency = executable.EndsWith("ffprobe.exe", StringComparison.OrdinalIgnoreCase)
            || executable.Equals("ffprobe", StringComparison.OrdinalIgnoreCase)
            ? "ffprobe"
            : "ffmpeg";

        string installHint;
        if (OperatingSystem.IsWindows())
        {
            installHint = "Windows: install a current FFmpeg build, e.g. `winget install Gyan.FFmpeg` (or `choco install ffmpeg`).";
        }
        else if (OperatingSystem.IsMacOS())
        {
            installHint = "macOS: install a current FFmpeg build, e.g. `brew install ffmpeg`.";
        }
        else
        {
            installHint = "Linux: install a current FFmpeg build, e.g. `sudo apt install ffmpeg` (or your distro equivalent).";
        }

        return $"Missing required dependency: {dependency}. AGENT ACTION REQUIRED for probe/extract: download FFmpeg and set environment variable FFMPEG_BIN_DIR to a folder containing both ffmpeg and ffprobe executables, then retry. If you prefer system install, ensure `{dependency}` is available in PATH. {installHint}";
    }

    private static double RoundSeconds(TimeSpan value)
        => Math.Round(value.TotalSeconds, 3, MidpointRounding.AwayFromZero);
}
