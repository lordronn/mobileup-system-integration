package ru.mobileup.cert;

import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;

@Component
@ConditionalOnProperty(name = "exchange.enabled", matchIfMissing = true)
class Delivery {
    private static final Logger LOG = LoggerFactory.getLogger(Delivery.class);
    private final WorkQueue queue;
    private final EmulatorClient client;
    private final Results results;
    private final Problems problems;
    private final JdbcTemplate db;
    private final ExchangeSettings settings;
    private final ExecutorService pool;
    private final Semaphore permits;

    Delivery(WorkQueue queue, EmulatorClient client, Results results, Problems problems, JdbcTemplate db,
             ExchangeSettings settings) {
        this.queue = queue;
        this.client = client;
        this.results = results;
        this.problems = problems;
        this.db = db;
        this.settings = settings;
        pool = Executors.newFixedThreadPool(settings.workers());
        permits = new Semaphore(settings.workers());
    }

    @Scheduled(fixedDelayString = "${exchange.poll-ms}")
    void dispatch() {
        for (int i = 0; i < settings.workers() && permits.tryAcquire(); i++) {
            try {
                WorkQueue.Attempt a = queue.claim();
                if (a == null) {
                    permits.release();
                    break;
                }
                pool.submit(() -> {
                    try {
                        // Neither claim nor finish holds a transaction across the HTTP request.
                        results.finish(a, client.execute(a));
                    } catch (RuntimeException error) {
                        LOG.error("Попытка {} не завершена, будет восстановлена по аренде. {}",
                                a.id(), error.getClass().getSimpleName());
                    } finally {
                        permits.release();
                    }
                });
            } catch (RuntimeException ex) {
                permits.release();
                LOG.warn("Доставка приостановлена до следующего опроса. {}", ex.getClass().getSimpleName());
                break;
            }
        }
    }

    @Scheduled(fixedDelay = 500)
    @Transactional
    void detectDelays() {
        db.queryForList("""
                select j.id from jobs j where j.status='ACCEPTED'
                and j.accepted_at <= statement_timestamp()-?*interval '1 second'
                and not exists (select 1 from problems p where p.job_id=j.id and p.boundary='WAIT' and not p.resolved)
                limit 100 for no key update of j skip locked
                """, UUID.class, settings.reconcileSeconds()).forEach(id ->
                problems.open(id, "WAIT", "DELAY", "Внешняя система задерживает результат.", null, null));
    }

    @PreDestroy
    void stop() throws InterruptedException {
        pool.shutdown();
        if (!pool.awaitTermination(3, TimeUnit.SECONDS)) pool.shutdownNow();
    }
}
