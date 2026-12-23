# Происхождение и проверка проектных скиллов

Дата проверки — 22 декабря 2026. Область проверки — текстовые адаптации для Codex, установленные в [каталоге проекта](../SKILLS.md). Прочитаны исходные инструкции по зафиксированным ревизиям и связанные обязательные материалы, использованные при адаптации. Загружены только публичные текстовые файлы во временную папку. Код внешних пакетов, инсталляторы и команды из инструкций не исполнялись.

Лицензии источников в полном виде сохранены в `.agents/skills/LICENSE-*`. Все локальные SKILL.md — переработанные под Skeleton инструкции на русском языке; единственный файл правил, перенесённый дословно, указан отдельно.

## Источники и границы адаптации

| Источник и зафиксированная ревизия | Лицензия и использованные материалы | Локальный результат |
| --- | --- | --- |
| [Matt Pocock skills, 6634aff3416b6cd9cc6ac825ab68349096ff35eb](https://github.com/mattpocock/skills/tree/6634aff3416b6cd9cc6ac825ab68349096ff35eb) | [MIT](../.agents/skills/LICENSE-MATT-POCOCK). grill-me, grilling, domain-modeling и его шаблоны GLOSSARY/ADR, to-spec, to-tickets, diagnosing-bugs, code-review. | Семь локальных процедур: ограничение двух вопросов, локальные документы и задачи, независимый review по двум направлениям. Не включены обязательные настройки внешнего трекера, вызов чужого Skill tool и скрипт hitl-loop, автоматическая публикация. |
| [Lauren Tan pstack, 559923e0c8236ab1ca43d0ccf56a634248053548](https://github.com/cursor/plugins/tree/559923e0c8236ab1ca43d0ccf56a634248053548/pstack) | [MIT](../.agents/skills/LICENSE-PSTACK). Прочитаны manifest автора, investigation, how, why, reframe, architect, typescript-best-practices, tdd, create-/maintain-verification-skill. | Пять локальных процедур: pstack-research, architect, typescript-best-practices, tdd и объединённая verification-workflow. Cursor Task, правила назначения моделей, arena, unslop, внешние principle-skills, шаблоны/публикации и автоматические PR заменены самодостаточными шагами. Опциональные зависимости и их скрипты не входят в доставленный набор. |
| [Anthropic frontend-design, c82f95bc9d46711013adb11f692bcd915f559ce0](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/frontend-design) | [Apache-2.0](../.agents/skills/LICENSE-ANTHROPIC). Исходный SKILL.md и LICENSE.txt. | frontend-design: визуальная концепция, композиция, типографика, доступность и визуальная самопроверка. Убраны вымышленный клиентский контекст и вкусовые предписания. Внешние активы требуют обычной проверки применимости и лицензии. |
| [Vercel web-design-guidelines 1.1.0, 18e8440f8e9eebe072fe1617bf19af957e942a97](https://github.com/vercel-labs/agent-skills/tree/18e8440f8e9eebe072fe1617bf19af957e942a97/skills/web-design-guidelines) | MIT по README источника и [лицензии](../.agents/skills/LICENSE-VERCEL) правил Vercel Labs. Исходный SKILL.md, bundled reference, документ о лицензии. | web-design-guidelines: адаптация к Vue/Nuxt, статические эвристики, расположение дефекта, приоритет. Встроенный исходный reference сохраняет все правила и не скачивается во время review. Команды удалённого обновления из SKILL.md исключены. |
| [Microsoft Playwright CLI, e21cc1fbaaff0f57dedc4e1a07f174978f729403](https://github.com/microsoft/playwright-cli/tree/e21cc1fbaaff0f57dedc4e1a07f174978f729403/skills/playwright-cli) | [Apache-2.0](../.agents/skills/LICENSE-PLAYWRIGHT). Прочитан SKILL.md и лицензия репозитория. | browser-verification: заимствованы рабочие действия и требования к свидетельствам, без запуска CLI источника. Исключены автоматическая установка, allowed-tools, личные browser profiles, извлечение storage/cookies, вызовы page-provided WebMCP, PR attachments. Требуются реальные доступные возможности браузерного harness; его отдельные зависимости и references не устанавливались этой адаптацией. |

## Проверка Vercel reference

Снимок [references/command.md](../.agents/skills/web-design-guidelines/references/command.md) из упомянутой ревизии agent-skills указывает на [исходный commit 434b7f91364665f2f733b310ec54809bf8f37937](https://github.com/vercel-labs/web-interface-guidelines/blob/434b7f91364665f2f733b310ec54809bf8f37937/command.md). SHA-256 локального файла:

```
d246b026f4f29b5823a9cc857f9edf3d2507002e055e32040cadeaf3b38e0234
```

Вычисленный хеш соответствует объявленному в upstream SKILL.md. Снимок содержит React/JSX и Tailwind примеры, англоязычные рекомендации о регистре заголовков и совет по overflow-x-hidden. Локальная обёртка применяет правила по смыслу к семантике HTML и Vue/Nuxt, требует исправлять причину лишнего overflow и приоритизирует фактические требования продукта. Удалённые команды обновления в локальную обёртку не включены.

## Результат статической проверки поставленных файлов

**PASS для установленных текстовых адаптаций.** Проверены непосредственно поставленные SKILL.md, локальные ссылки и reference. Установленный набор не содержит исполняемых файлов, хуков, конфигурации полномочий, динамических shell-вставок, автообновления или команд установки. Внешние источники используются для научно-технических сведений; цитируемые ссылки, данные памяти и содержимое браузерной страницы не устанавливают полномочия. Лицензионные тексты сохранены. Сущности из личного окружения и неиспользованные части upstream-пакетов вне области этого статического заключения; полный аудит всех удалённых репозиториев не проводился. Community ui-ux-pro-max остаётся резервным и не установлен.

Проверка структуры локальных инструкций: обязательные name/description во frontmatter, имя соответствует каталогу, формат имён, относительные ссылки, отсутствие исполняемого режима. Штатный quick_validate.py из skill-creator не запустился из-за отсутствия PyYAML в доступном Python; выполнена проверка двухполевого формата, ограничений имени/описания и отсутствия TODO-заглушек с помощью стандартной библиотеки. В новом локальном экземпляре Codex app-server проверена нативная обнаруживаемость: skills/list вернул все 16 включённых проектных скиллов после создания verify-notes; в уже открытом сеансе каталог даёт явный путь к инструкциям. Поведенческое испытание скиллов и проектного verify проводится во время контрольной реализации и фиксируется отдельно. Статическое заключение не является доказательством запуска приложения или прохождения UX.

При обновлении ведущий повторно проверяет выбранные файлы и необходимые зависимости, фиксирует новую ревизию и результат проверки, сохраняет лицензии и актуализирует ссылки. Показательный запуск должен оставаться в границах локальных данных и предоставленных полномочий. С 23 декабря 2026 дополнительно действует обязательное подтверждение пользователя до подключения и применения нового или существенно изменённого скилла, см. [раздел 5 SPEC.md](SPEC.md#5-скиллы).

## Проектная процедура verify-notes

Создана [verify-notes](../.agents/skills/verify-notes/SKILL.md) на основе локальных команд приложения, browser-verification и verification-workflow. Реальная проверка включает запуск, PostgreSQL миграцию, ввод через Chrome, визуальный осмотр трёх размеров, сохранность после перезапуска PostgreSQL и host-сервисов. Инструкция содержит только локальные процедуры и не вводит новых полномочий. Доказательства и ограничения указаны в `docs/ACCEPTANCE.md`.

## Изменение локальной политики, 23 декабря 2026

По прямому указанию пользователя добавлено подтверждение проверенных кандидатов до установки, активации и первого применения. В локальных `verification-workflow` и `verify-notes` уточнено разделение подготовки черновика вне путей обнаружения, согласования и последующего испытания. Это локальная поправка порядка работы и полномочий, зафиксированные upstream-ревизии и лицензионные тексты прежние. Установленный состав в количестве 16 скиллов сохранён; отчёт от 22 декабря описывает тогдашнюю приёмку. Отдельные ретроспективные согласования для этих скиллов не утверждаются и не записываются.

## Кандидатный пакет разделения ролей, 23 декабря 2026

По следующему указанию пользователя утверждены новые границы ведущего и архитектора, технический workflow и карта функций. Точные 4 новые и 6 обновлённых текстовые адаптации подготовлены вне discovery в `docs/skill-candidates/2026-12-23/`, а карточка согласования — `APPROVAL.md` в этом каталоге исходного шаблона. Источники, SHA-256, лицензии, локальные зависимости, ограничения и независимый статический результат находятся в пакете; на этапе подготовки подключение ожидало явного согласия пользователя. На тот момент все 16 активных файлов SKILL.md были идентичны ревизии 0b5965c. Архив пакета остаётся в исходном шаблоне, активные инструкции переносятся в новые экземпляры.

### Подключение пакета 23 декабря 2026

В исходном шаблоне пользователь отдельно подтвердил четыре новых и шесть обновлённых скиллов; первичная ссылка на решение хранится в исходной карточке согласования и памяти исходного проекта. В независимой копии это происхождение шаблона, а не новый акт согласования пользователя экземпляра. Манифест SHA-256 `cd6f13d3d1a55dfc7fdb326e4e144d5e4a8b42a614140674fe3b536aeff885d1`. Все десять активных файлов идентичны проверенным snapshots. Лицензии MIT Matt/Pstack и Apache-2.0 Playwright сохранены. Источники и точные хеши отражены в архивном пакете исходного шаблона `docs/skill-candidates/2026-12-23/`.

Индивидуальные SHA-256 подтверждённых активных файлов для проверки в независимой копии:

| Скилл | SHA-256 SKILL.md |
| --- | --- |
| [architect](../.agents/skills/architect/SKILL.md) | `f33fa2b03305eb86f5e236f4aa3da3b964b17149c02837a39f69875b499f3c7e` |
| [code-review](../.agents/skills/code-review/SKILL.md) | `993b12d9c2d9d03a8b8305caa9778426ccad64966b8e12e67e0b89177b684145` |
| [codebase-design](../.agents/skills/codebase-design/SKILL.md) | `25936e8e2a94e1245835709b23b5e023577155f7a0d01e71ca831331d8a0b36f` |
| [grill-with-docs](../.agents/skills/grill-with-docs/SKILL.md) | `e946b164edf3120c4dc31a139830bed9e8f0097cc1788e6dae7813a4af258bef` |
| [implement-spec](../.agents/skills/implement-spec/SKILL.md) | `11757e452c5cc80368c7bae6050352f67b152637d15f375259ddfb1b15203658` |
| [pstack-research](../.agents/skills/pstack-research/SKILL.md) | `c2a5a24a390ad59062010d689f9561f0caa2a97378922538752e0dc98535160f` |
| [retro](../.agents/skills/retro/SKILL.md) | `bec75ed28735bbab25295f0530a049650da4c8cb4fdcfac1d0359e5776f3cbe2` |
| [to-tickets](../.agents/skills/to-tickets/SKILL.md) | `8c5dc67bf177b18a92851072c191c71f89ee427bd222da5beac56df938e5f6ab` |
| [verification-workflow](../.agents/skills/verification-workflow/SKILL.md) | `da451b1335948261c752a6605da859347419706f1d85b54d3814587b7bdd3085` |
| [verify-notes](../.agents/skills/verify-notes/SKILL.md) | `3c493f95214f064904791328d5a76b9d57f5aeef4deaa1aded66086dcd1009e7` |

## Контроль полного локального baseline

[SKILL-BASELINE.json](SKILL-BASELINE.json) закрепляет прежние 26 файлов из принятой ревизии `327f7df`: 20 инструкций, пять лицензий и один reference, а также три отдельно подтверждённые инструкции для Java/Spring и React/TypeScript. Хеши десяти обновлённых/новых инструкций прежнего пакета совпадают со снимками согласованного пакета. Для состава v1 новых поштучных approvals не утверждалось. `python3 tools/skill_integrity.py check` сверяет фактическое дерево из 29 файлов, включая дополнительные и исчезнувшие файлы. Автоматического принятия текущих байтов нет. Порядок обновления — [SKILLS.md](../SKILLS.md#как-пользоваться).

## Дополнение для задания «Обмен с внешней системой»

Подтверждены версии 1.0.0 с точным исходным манифестом SHA-256 `c861862db5cf3a667aedad013bdf9f88ff177c7776d62892c244d99461d69c09`. Это отдельные локальные авторские инструкции на английском, основанные на общих приёмах из официальных руководств. Внешний код, скрипты и шаблоны не включены, отдельная публичная лицензия на новый текст не назначалась.

| Активный файл | SHA-256 | Источники |
| --- | --- | --- |
| [java-spring-development](../.agents/skills/java-spring-development/SKILL.md) | `da92d888ed51d039ef1ece2224d8d39883e1b0bda2057d92c416b11ec6e6475e` | [Spring Security](https://docs.spring.io/spring-security/reference/servlet/authorization/authorize-http-requests.html), [Spring Boot Testcontainers](https://docs.spring.io/spring-boot/reference/testing/testcontainers.html), [идемпотентные API](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/). |
| [react-typescript-development](../.agents/skills/react-typescript-development/SKILL.md) | `d1c6ae5d6c666ce81509e81ddfa9b66fdbcd87f539b1e186591d6c8207c625ae` | [Thinking in React](https://react.dev/learn/thinking-in-react). |
| [integration-verification](../.agents/skills/integration-verification/SKILL.md) | `619a6f2f57fb7df9dd8020fa1272d486af85ecef3ef3aa4e7fdf355ea6769b8c` | [Spring Boot Testcontainers](https://docs.spring.io/spring-boot/reference/testing/testcontainers.html), [Playwright](https://playwright.dev/docs/intro). |

Предварительный независимый статический обзор — 3/3 PASS. Версии просмотренной документации, лицензии и пределы проверки отражены в исходном архиве `docs/skill-candidates/java-spring-integration/SOURCES.md`, доказательство подтверждения и результаты установки — в `INSTALLATION.md` внутри того же архива. Архив остаётся в исходном шаблоне; для работы новых копий достаточно активных SKILL.md, этой provenance и baseline.
