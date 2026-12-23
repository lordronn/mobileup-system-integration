# Независимые сквозные проверки

Python 3, стандартная библиотека, Docker Compose и PostgreSQL стенда. Скрипты используют реальный HTTP двух Java-сервисов и независимо читают реестры двух БД через владельцев `certapp` и `certemu`. Тестовые получатели вымышлены и уникальны для запуска. Секреты берутся из локальной конфигурации стенда и не записываются в отчёты.

## Сценарии и свидетельства

| Сценарии harness | SPEC | Дополняющие проверки |
| --- | --- | --- |
| intentions, stages_and_parent, report_precision | AC-01, 02, 07; B-01, 02, 07 | BackendTest concurrentIntentAndOwner, rejectedParentIsImmutableAndOwned; восстановление намерения браузером |
| automatic_retry_after_lost_response, manual_retry_after_lost_response, lost_and_concurrent, events, callback_shared_id | AC-03, 04, 11; B-03, 04 | BackendTest expiredLeaseAndLateResponseDoNotOverwriteFinal, sharedEventAcrossOperationsAppliesOnlyOnce; EmulatorDurabilityTest concurrentPutAndIndependentIssuance, lostResponseOccursAfterIssuanceAndRetryKeepsTheCertificate |
| restart_boundaries, lost_callback_acknowledgement, permanent_and_rate | AC-05, 06, 11; B-05–07, 11, 12 | BackendTest permanentErrorSurvivesManualFailureUntilSuccessfulHttp, realHttpRetryAfterAndProtocolClassification; EmulatorDurabilityTest callbackTemporaryFailureAndPermanentDiagnosticSurviveRestart, expiredLeaseRecoversAndStaleCompletionCannotOverwriteResult |
| reconciliation, reconcile_rejected, periodic_reconciliation, deferral, independent_problem_during_deferral | AC-08, 09, 11; B-08, 09 | BackendTest onlyNewAuthoritativeCheckClearsDiscrepancy, notFoundBeforeAcceptanceReleasesDeliveryButRetainsConflictUntilFound, deferKeepsIdentityAndDeadlineOnRepeatAndResolvesEarly |
| incident, permissions, admin_access, profile_off | AC-06, 10, 15; B-10, 11 | BackendTest incidentRequiresOperatorCommentAndVersion, permissionsInputAndRollback; EmulatorDurabilityTest errorsRejectionAndAuthorizationDoNotCreateUnintendedEffects |
| load.py normal, recovery | AC-13 | Три независимые нормальные нагрузки и отдельное восстановление |

Для потери ответа после выдачи отдельные сценарии проверяют только реальные PUT приложения. Попытки сопоставляются по attempt ID между `certapp.history` и `certemu.requests`; фиксируются время первого таймаута, записанная дата следующего автоповтора, отсутствие ранних GET и поздний callback. Отдельно доказаны чистый автоповтор и команда оператора после сохранения автоматического повтора. Параллельные прямые PUT harness в `lost_and_concurrent` дополнительно проверяют идемпотентность внешней границы.

Границы отчёта по обычному внешнему сертификату проверяются на равенстве, ±1 нс и +100 нс, включая эквивалентную часовую зону. Сценарий `reconcile_rejected` получает отказ через реальный GET при удержанном уведомлении. `independent_problem_during_deferral` проверяет два отдельных ID проблем, неизменный исходный срок, независимое разрешение доставки и конфликта. `periodic_reconciliation` измеряет интервалы между первым PUT и двумя последующими автоматическими GET, каждая успешная проверка подтверждается сопоставлением attempt ID двух БД и историей. Проверяются открытие DELAY после 30 с ожидания, восстановление и единственная выдача. Длительный сценарий выполняется одновременно с ранними проверками обмена и завершается до всех управляемых рестартов.

Живая UI-проверка, межбазовые полномочия до/после рестарта общей БД и аудит комплекта сдачи требуют отдельного прохода. Harness дополняет сервисные Maven-тесты, включая управляемые модельные границы просроченной аренды, позднего ответа и недостоверного ответа GET.

Используйте только изолированный проект `check`. Скрипт перезапускает его сервисы, отключает и восстанавливает административный профиль эмулятора и останавливает БД в аварийном сценарии. Назначьте ему свободный диапазон 18180–18182 и исключите параллельные проверки того же стенда.

```sh
python3 scripts/stand.py --stand check up --services-only
python3 tests/exchange.py --stand check --out evidence/exchange-run-01
```

В результате появляются отдельные файлы `test-coverage.json`, `real-exchange.json`, `failure-recovery.json`, `concurrency.json`, `access-control.json` с общим invocation ID. `progress.json` сохраняет фактические завершённые сценарии по мере продвижения. Для диагностики можно указать `--cases` и отдельный новый каталог. Ограниченный прогон помечен targeted; его частичный результат не удостоверяет полный набор критериев.

## Нагрузка

Выполняйте последовательно на свободной группе портов 18380–18382. Для каждого из трёх повторов новый Compose-проект с пустым томом и именем `load-<suffix>`. Начальные 5000 заданий создаются командой seed-load, которая проверяет отсутствие предыдущих данных. Повторное наполнение прежней БД отклоняется. Пример:

```sh
for n in 1 2 3; do
    python3 scripts/stand.py --stand "load-final$n" up --services-only
    python3 scripts/stand.py --stand "load-final$n" seed-load
    python3 tests/load.py normal --stand "load-final$n" --out "evidence/load-$n.json"
    python3 scripts/stand.py --stand "load-final$n" release
done
python3 scripts/stand.py --stand load-outage up --services-only
python3 tests/load.py recovery --stand load-outage --out evidence/outage.json
python3 scripts/stand.py --stand load-outage release
python3 tests/load.py aggregate --out evidence/load-5000-20.json evidence/load-1.json evidence/load-2.json evidence/load-3.json evidence/outage.json
```

Операции выбираются псевдослучайно по фиксированному seed. Для 16 инициаторов каждый цикл в 40 запросов включает 24 списка, 11 карточек, 5 созданий. Для 4 операторов — 24 списка, 6 карточек, 10 команд сверки, что даёт целевой суммарный профиль 60/25/10/5. Конечные неполные циклы и разное фактическое время запросов отражаются в наблюдаемом распределении. Пауза каждого авторизованного пользователя 1–3 с. Метрики HTTP и времени подтверждённой выдачи исключают прогрев, постусловия учитывают и прогрев. Raw samples сохраняются в `*.requests.json`.

Формальные длительности — 60 секунд прогрева и 300 измерения; отдельный сценарий останавливает эмулятор на 60 секунд и проверяет завершение 20 заданий за 120 секунд восстановления. Короткий диагностический запуск требует `--smoke` и никогда не проходит агрегатор формальной нагрузки. Существующие отчёты защищены от перезаписи.
