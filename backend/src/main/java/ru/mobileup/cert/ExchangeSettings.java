package ru.mobileup.cert;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("exchange")
record ExchangeSettings(int workers, int leaseSeconds, int retryBaseSeconds, int retryCapSeconds,
                        int attentionAfter, int reconcileSeconds, int timeoutMs, int pollMs) {
    ExchangeSettings {
        if (workers < 1 || workers > 64 || timeoutMs < 1 || leaseSeconds * 1000L <= timeoutMs
                || retryBaseSeconds < 1 || retryCapSeconds < retryBaseSeconds || retryCapSeconds > 60
                || attentionAfter < 1 || reconcileSeconds < 1 || reconcileSeconds > 30 || pollMs < 1) {
            throw new IllegalArgumentException("Некорректные параметры обмена");
        }
    }

    long checkDelayMs() {
        // The interval includes the previous HTTP response and the next poll.
        // Leave two polls of slack for scheduling and commit overhead.
        return Math.max(pollMs, reconcileSeconds * 1000L - timeoutMs - 2L * pollMs);
    }
}
