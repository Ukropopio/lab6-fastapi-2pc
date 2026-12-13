# Лабораторна робота №6 — розподілений магазин з 2PC (AWS)

Реалізація для **рівня 2**: три сервіси на окремих EC2, один RDS MySQL з трьома ізольованими базами даних, S3 для чеків, координатор 2PC, журнал транзакцій, відновлення після перезапуску та скрипти конкурентного тестування.

> Розгортання в AWS тут не виконувалось: потрібні ваші тимчасові credentials AWS Academy Learner Lab, EC2 key pair і публічний Git-репозиторій. Проєкт містить код та Terraform, які потрібно адаптувати до вашого акаунта й перевірити в Learner Lab.

## 1. Структура

```text
services/
  common/       DB connection, config, FastAPI internal authentication
  shop/         FastAPI public API :8080, 2PC coordinator, tx_log, S3 receipts
  warehouse/    FastAPI participant API :8081, stock reservation
  bank/         FastAPI participant API :8082, account reservation
scripts/
  bootstrap_db.py   creates three DBs and scoped DB users
  wait_db.py        waits until the app DB is reachable
  load_test.py      concurrent buying test
  verify.py         checks stock/balance/order invariants
  backup.sh         dumps DBs and uploads them to S3
terraform/          VPC-default networking, SGs, RDS, S3, three EC2, user data
```

## 2. Локальний запуск (Docker Compose)

Потрібні Docker Engine і Docker Compose plugin.

```bash
docker compose up -d
```

Перший запуск може завантажувати Python-залежності. Контейнери запускають застосунки командами `uvicorn services.<service>.app:app`. Перевірте:

```bash
curl http://localhost:8080/health
curl -X POST http://localhost:8080/admin/reset
curl -X POST http://localhost:8080/orders \\
  -H 'Content-Type: application/json' \\
  -d '{"user":"u1","product":"p1","qty":1}'
curl http://localhost:8080/state
```

Локальний S3 замінений директорією `local_s3/receipts/`; у AWS за наявності `S3_BUCKET` чеки надсилаються у справжній S3.

Для повного перезапуску локальної БД:

```bash
docker compose down -v
docker compose up -d
```

## 3. Конкурентне тестування

20 покупців, один товар кожному:

```bash
python -m pip install -r requirements.txt
python scripts/load_test.py --base-url http://localhost:8080 --users 20
python scripts/verify.py --base-url http://localhost:8080
```

Для сценарію 1.3 (два одночасні замовлення від `u1`, якому вистачає лише на одну станцію):

```bash
python scripts/double_click.py --base-url http://localhost:8080 --reset
```

Очікування для коректного режиму: 10 відповідей `201`, 10 — `409`, залишок `p1=0`, 10 000 грн списано. Баланс жодного користувача не від'ємний.

### Демонстрація race condition (лише для лабораторного експерименту)

На EC2 складу відредагуйте `/etc/lab6-warehouse.env`, встановивши `NAIVE_RESERVATION=1`, потім:

```bash
sudo systemctl restart warehouse
```

Виконайте навантажувальний тест з 20 користувачами. Це навмисно небезпечний режим: `SELECT`, пауза 0,2 с, окремий `UPDATE` може дозволити багатьом потокам побачити один і той самий залишок. Після експерименту обов'язково поверніть `NAIVE_RESERVATION=0` і перезапустіть сервіс.

Аналогічний тест подвійного списання можна показати для банку через `NAIVE_CHARGE=1`, але не залишайте його увімкненим.

## 4. API магазину (FastAPI)

Сервіси побудовані на FastAPI та запускаються ASGI-сервером Uvicorn. Автоматична документація API доступна на `/docs` (наприклад, `http://localhost:8080/docs` для Shop; для внутрішніх сервісів — на їхніх приватних адресах/локальних портах).

- `POST /orders` — JSON `{"user":"u1","product":"p1","qty":1}`. Відповіді: `201 CONFIRMED`, `409 out_of_stock`, `402 insufficient_funds`, `503 service_unavailable`.
- `GET /orders/<id>` — стан конкретного замовлення.
- `GET /state` — залишки, баланси та кількість замовлень за статусами.
- `POST /admin/reset` — відновлює початкові дані складу та банку й очищає shop.
- `GET /admin/tx-log` — допоміжний endpoint для журналу координатора; `GET /admin/participants` показує PREPARED у кожного учасника.

Початкові дані: `p1` — 10 одиниць по 1000 грн; `u1`–`u20` — по 1500 грн.

## 5. Як працює 2PC

1. Shop створює `orders(PENDING)` і `tx_log(STARTED)`.
2. Warehouse атомарно утримує товар умовним `UPDATE ... WHERE qty >= ...`, зберігає `PREPARED` і голосує YES/NO.
3. Bank атомарно утримує гроші умовним `UPDATE ... WHERE balance >= ...`, зберігає `PREPARED` і голосує YES/NO.
4. Якщо обидва голоси YES, shop записує `COMMIT` у `tx_log` і `CONFIRMED` у `orders` в одній транзакції своєї БД. Інакше записує `ABORT` і `FAILED`.
5. Лише після стійкого запису рішення shop надсилає commit/abort. Кожне підтвердження учасника зберігається в `warehouse_acked` / `bank_acked`; background worker повторює доставку, якщо учасник недоступний. Після COMMIT shop одразу намагається записати чек у S3; якщо S3 тимчасово недоступний, worker повторює спробу.
6. Після рестарту shop рядки `STARTED` без рішення скасовуються; раніше зафіксовані COMMIT/ABORT повторно доставляються учасникам. Колонки `warehouse_acked` та `bank_acked` зберігають підтвердження доставки; worker обробляє лише непідтверджені рішення.
7. PREPARED і утримані ресурси живуть у БД учасника. Повторні commit/abort ідемпотентні.

`DECISION_DELAY` додає паузу після голосування для демонстрації сценаріїв збою та блокування. FastAPI запускається через Uvicorn. Обробники, що виконують синхронні SQL/HTTP виклики, оголошені як звичайні `def`, тому FastAPI виконує їх у thread pool; `time.sleep` в одному запиті не блокує event loop і не зупиняє інші запити.

## 6. AWS Learner Lab: підготовка

1. Створіть порожній **публічний** GitHub/GitLab репозиторій і завантажте туди вміст цієї папки. Terraform user data клонує репозиторій по HTTPS.
2. У регіоні `us-east-1` створіть або перевірте існуючу EC2 key pair.
3. Дізнайтесь свою публічну IPv4 адресу та задайте `ssh_cidr = "ВАША_IP/32"`.
4. Активуйте Learner Lab та оновіть AWS CLI credentials у терміналі/CloudShell. Не додавайте credentials у репозиторій.
5. Переконайтесь, що default VPC має щонайменше дві підмережі в різних Availability Zones. Цей Terraform використовує default VPC.

У каталозі `terraform/`:

```bash
cp terraform.tfvars.example terraform.tfvars
# Відредагуйте terraform.tfvars: key_name, ssh_cidr, repo_url та паролі
terraform init
terraform fmt -recursive
terraform validate
terraform plan
terraform apply
```

Після `apply` Terraform виведе `shop_api_url`, `shop_public_ip`, приватні IP учасників, endpoint RDS і назву S3 bucket. EC2 user data встановлює Python-залежності, клонує код, створює обмежених DB-користувачів, налаштовує systemd (`Restart=always`) і запускає сервіси.

Перевірка:

```bash
curl http://SHOP_PUBLIC_IP:8080/health
curl -X POST http://SHOP_PUBLIC_IP:8080/admin/reset
curl http://SHOP_PUBLIC_IP:8080/state
```

Дайте user data кілька хвилин після `terraform apply`. Якщо сервіс не стартував, під'єднайтесь SSH до Shop і дивіться:

```bash
sudo tail -n 200 /var/log/lab6-user-data.log
sudo journalctl -u shop -n 200 --no-pager
sudo systemctl status shop
```

Для Warehouse/Bank SSH доступ також обмежений вашою IP, але API порти відкриті лише від Security Group Shop. Вхідні HTTP 8081/8082 не відкриті для Інтернету.

## 7. Налаштування сценаріїв відмови 2PC

На Shop:

```bash
sudo sh -c 'echo DECISION_DELAY=30 >> /etc/lab6-shop.env'
sudo systemctl restart shop
```

Під час демонстрації знайдіть `tx_id`:

```bash
curl http://localhost:8080/admin/tx-log
```

Перевірте учасника з інстансу Shop:

```bash
curl -H "X-Internal-Token: YOUR_INTERNAL_TOKEN" http://WAREHOUSE_PRIVATE_IP:8081/tx/TX_ID
curl -H "X-Internal-Token: YOUR_INTERNAL_TOKEN" http://BANK_PRIVATE_IP:8082/tx/TX_ID
```

Для аварійного завершення координатора:

```bash
sudo systemctl kill -s SIGKILL shop
sudo journalctl -u shop -f
```

Для зупинки Банку:

```bash
sudo systemctl stop bank
sudo systemctl start bank
```

Після експерименту поверніть `DECISION_DELAY=0` і перезапустіть Shop.

> Токен `INTERNAL_API_TOKEN` зберігається в `/etc/lab6-shop.env`. Не вставляйте його в публічний звіт чи Git.

## 8. Резервна копія RDS у S3

На інстансі Shop скрипт `scripts/backup.sh` використовує `mysqldump` і AWS CLI. Для дампу всіх трьох БД потрібен окремий DB-користувач із read privileges на всі три БД; звичайний `shop_user` навмисно не має такого доступу. Для лабораторної створіть тимчасового backup-користувача з мінімальними `SELECT`, `SHOW VIEW`, `TRIGGER`, `LOCK TABLES` правами, передайте його через env `DB_USER`/`DB_PASSWORD`, виконайте скрипт і видаліть користувача після перевірки.

Команда (після встановлення `aws` CLI та налаштування backup credentials):

```bash
export DB_HOST=RDS_ENDPOINT DB_PORT=3306 DB_USER=backup_user DB_PASSWORD='...' S3_BUCKET=BUCKET_NAME
bash scripts/backup.sh
```

## 9. Очищення AWS

Обов'язково в кінці сесії:

```bash
cd terraform
terraform destroy
```

S3 bucket налаштований з `force_destroy = true`, тому чеки/backup в цьому лабораторному бакеті будуть видалені разом із ресурсами. Завантажте докази у звіт до знищення ресурсів.

## 10. Відомі обмеження та що перевірити

- Це навчальний каркас, а не production-рішення: `/admin/reset` і `/admin/tx-log` варто закрити/прибрати у production; для публічного shop API додайте rate limiting та автентифікацію.
- Перед здачею запустіть усі сценарії фактично у Learner Lab. Не вставляйте в звіт очікувані результати замість отриманих.
- Доступ EC2 до S3 спирається на наданий AWS Academy профіль `LabInstanceProfile`; перевірте, що він має дозволи `s3:PutObject` для бакета. У цьому Terraform власна IAM-роль не створюється.
- Для backup script потрібен окремий привілейований DB-user; окремі облікові дані сервісів навмисно не мають доступу до чужих БД.
- Для демонстрації lock та відмов переконайтесь, що учасники мають PREPARED до `SIGKILL` або `systemctl stop`.
- Код реалізує Level 1 режим через `PROTOCOL=1` та Level 2 через `PROTOCOL=2pc`; за замовчуванням використовується 2PC. Щоб переключити, змініть `/etc/lab6-shop.env` і перезапустіть `shop`.
- Для подвійного натискання використовуйте `python scripts/double_click.py --reset`; скрипт запускає два HTTP-запити від одного покупця одночасно.

## 11. Звіт

Шаблон із розділами та таблицями для фактичних доказів — `docs/REPORT_TEMPLATE.md`. Діаграми у `docs/*.mmd` можна відрендерити в Mermaid Live Editor або безпосередньо в GitHub. Для Level 1 є `docs/sequence-level1-success.mmd`, для Level 2 — успішна та ABORT-послідовності.
