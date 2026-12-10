namespace PulseAgent.Core;

/// <summary>How a finished send is read: unreachable is expected around boot, shutdown and sleep,
/// while a refusal from the server repeats until something changes.</summary>
public enum SendClass
{
    Ok,
    /// <summary>The network or server could not be reached: offline, DNS, timeout, cancelled.</summary>
    Transient,
    /// <summary>The server answered 401 or 403, or asked for a client certificate it did not get.</summary>
    Refused,
    /// <summary>Anything else: a missing setting, a 5xx.</summary>
    Failed,
}

public enum LogLevel { Info, Warn, Error }

/// <summary>What to log for one send, and at which level.</summary>
public sealed record SendVerdict(LogLevel Level, string Message);

/// <summary>Tracks send health: counts consecutive failures to reach the server so the log
/// escalates only for a sustained outage, and backs off after a permanent refusal.</summary>
public sealed class SendHealth
{
    public const int WarnAfterFailures = 3;
    public static readonly TimeSpan WarnAfter = TimeSpan.FromMinutes(30);
    public static readonly TimeSpan RefusalBackoff = TimeSpan.FromHours(6);

    private DateTimeOffset? failingSince;
    private DateTimeOffset? backoffUntil;
    private bool warnedOutage;
    private string? loggedReason;

    public int Failures { get; private set; }

    public static SendClass Classify(SendResult result)
    {
        if (result.Ok) return SendClass.Ok;
        if (result.Status is { } status) return status is 401 or 403 ? SendClass.Refused : SendClass.Failed;
        var error = result.Error ?? "";
        if (error.Contains("no ingest address", StringComparison.OrdinalIgnoreCase)) return SendClass.Failed;
        if (error.Contains("client certificate", StringComparison.OrdinalIgnoreCase)) return SendClass.Refused;
        return SendClass.Transient;
    }

    /// <summary>Sends made as the computer goes up or down, where an unreachable network is the norm.</summary>
    public static bool IsLifecycle(string type) => type is "boot" or "shutdown" or "sleep" or "wake";

    public bool IsBackingOff(DateTimeOffset now) => backoffUntil is { } until && now < until;

    /// <summary>Takes in one result and says what to log. <paramref name="what"/> describes the send.</summary>
    public SendVerdict Record(SendResult result, string type, string what, DateTimeOffset now)
    {
        switch (Classify(result))
        {
            case SendClass.Ok:
                var recovered = Failures > 0 || backoffUntil is not null;
                Failures = 0; failingSince = null; warnedOutage = false; backoffUntil = null; loggedReason = null;
                return new(LogLevel.Info, recovered ? $"{what} -> {result} (sending has recovered)" : $"{what} -> {result}");
            case SendClass.Transient:
                if (IsLifecycle(type)) return new(LogLevel.Info, $"{what} -> {result}");
                Failures++;
                failingSince ??= now;
                if (!warnedOutage && (Failures >= WarnAfterFailures || now - failingSince >= WarnAfter))
                {
                    warnedOutage = true;
                    return new(LogLevel.Warn, $"{what} -> {result} ({Failures} sends in a row have failed)");
                }
                return new(LogLevel.Info, $"{what} -> {result}");
            case SendClass.Refused:
                var reason = result.ToString();
                backoffUntil = now + RefusalBackoff;
                if (loggedReason == reason) return new(LogLevel.Info, $"{what} -> {reason}; still refused, pausing sends again");
                loggedReason = reason;
                return new(LogLevel.Warn, $"The server refused this device: {reason}. Pausing sends for {(int)RefusalBackoff.TotalHours} hours; the agent asks again then, or at next start");
            default:
                return new(LogLevel.Error, $"{what} -> {result}");
        }
    }
}
