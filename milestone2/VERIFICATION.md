# Як перевірити Milestone 2 (пункти 1–7)

Пункти 1–4 перевіряються локально. Усе, що стосується AWS (5, 6 і 7 у хмарі),
перевіряється в **AWS Academy sandbox** (Learner Lab, роль `voclabs`, регіон
**`us-east-1`**: інші регіони sandbox забороняє, і це видно з milestone1).

Усі команди виконуються в PowerShell із папки `milestone2`, якщо не сказано інше.

---

## 0. Підготовка (один раз)
```powershell
cd C:\Users\Юлія\cloud_architecture_lab1\milestone2
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt openapi-spec-validator
```

## Пункти 1–4 локально

### Автотести (пункти 2–4)
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
Очікується `27 passed`. Тести API запускаються двічі, з позначками
`[single-node]` і `[3-shards]`.

### Пункт 1: специфікація
```powershell
.\.venv\Scripts\openapi-spec-validator.exe api-spec.yaml
```
Очікується `api-spec.yaml: OK`. Щоб переглянути її візуально, вставте файл у
https://editor.swagger.io.

### Пункт 2: single-node
**Термінал 1:**
```powershell
.\.venv\Scripts\python.exe -m uvicorn coordinator:app --host 127.0.0.1 --port 8000
```
Найпростіше перевіряти через Swagger UI: http://127.0.0.1:8000/docs.

Або з **термінала 2**. Спершу вставте цей helper:
```powershell
$U = "http://127.0.0.1:8000"
function Send-Api($Method, $Path, $Body) {
    $json = if ($Body) { $Body | ConvertTo-Json -Compress -Depth 5 } else { $null }
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Method $Method -Uri "$U$Path" -ContentType "application/json" -Body $json
        "$($r.StatusCode) $($r.Content)"
    } catch { "$([int]$_.Exception.Response.StatusCode) $($_.ErrorDetails.Message)" }
}
```
Потім команди по черзі:
```powershell
Send-Api POST /tables @{ table_name = "sessions"; partition_key_name = "user_id"; sort_key_name = "ts" }        # 201
Send-Api POST /tables @{ table_name = "sessions"; partition_key_name = "user_id" }                             # 409
Send-Api POST /tables/sessions/records @{ partition_key = "u1"; sort_key = "001"; value = @{ device = "iOS" } } # 201 CREATE
Send-Api POST /tables/sessions/records @{ partition_key = "u1"; value = @{} }                                  # 400 немає sort key
Send-Api POST /tables/sessions/records/exists @{ partition_key = "u1"; sort_key = "001" }                      # 200 exists:true
Send-Api POST /tables/sessions/records/read @{ partition_key = "u1"; sort_key = "001" }                        # 200 READ
Send-Api POST /tables/sessions/records/query @{ partition_key = "u1" }                                         # 200 QUERY
Send-Api DELETE /tables/sessions/records @{ partition_key = "u1"; sort_key = "001" }                           # 204 DELETE
Send-Api GET /health                                                                                          # mode: single-node
```
> Використовуйте `127.0.0.1`, а не `localhost`. На Windows `localhost` спершу
> пробує IPv6 і додає ~2 с до кожного запиту.

### Пункти 3–4: шарди
**Термінали 3 і 4:**
```powershell
$env:SHARD_ID="shard-1"; $env:SHARD_URL="http://127.0.0.1:8001"; $env:COORDINATOR_URL="http://127.0.0.1:8000"; .\.venv\Scripts\python.exe -m uvicorn shard:app --host 127.0.0.1 --port 8001
```
```powershell
$env:SHARD_ID="shard-2"; $env:SHARD_URL="http://127.0.0.1:8002"; $env:COORDINATOR_URL="http://127.0.0.1:8000"; .\.venv\Scripts\python.exe -m uvicorn shard:app --host 127.0.0.1 --port 8002
```
Далі в терміналі 2:
```powershell
Send-Api GET /shards       # шарди зареєструвались самі
Send-Api GET /health       # mode: sharded; дані з single-node переїхали на шарди
1..100 | % { Send-Api POST /tables/sessions/records @{ partition_key = "user$_"; sort_key = "001"; value = @{ n = $_ } } } | Out-Null
Send-Api GET /shards       # records розподілені приблизно 50/50 (пункт 3)
Send-Api POST /tables/sessions/records/read @{ partition_key = "user42"; sort_key = "001" }   # 200 (пункт 4)
Send-Api DELETE /shards/shard-2   # moved_partitions > 0; усі 100 записів тепер на shard-1
```
Також перевірте:
- **Новий шард:** запустіть `shard-3` на порту 8003. `GET /shards` має показати,
  що на нього переїхала приблизно третина записів, а не всі.
- **Недоступний шард:** зупиніть шард через Ctrl+C і прочитайте ключ, що на ньому
  лежав. Очікується 503.

Smoke-тест, той самий, що запускає CI:
```powershell
.\.venv\Scripts\python.exe scripts\smoke_test.py http://127.0.0.1:8000 --shards 2
```

---

## AWS Academy: підготовка до кожної лабораторної сесії

1. **Запустіть сесію.** У Learner Lab натисніть **Start Lab** і дочекайтесь
   зеленого індикатора.
2. **Скопіюйте креденшели.** Відкрийте **AWS Details → AWS CLI: Show** і
   скопіюйте блок `[default]` з трьома рядками: `aws_access_key_id`,
   `aws_secret_access_key`, `aws_session_token`.
3. **Збережіть їх в окремий профіль**, щоб не перезаписати інші ключі. Відкрийте
   `%USERPROFILE%\.aws\credentials` і вставте блок під заголовком `[academy]`
   замість `[default]`. Потім у кожному новому терміналі:
   ```powershell
   $env:AWS_PROFILE = "academy"; $env:AWS_REGION = "us-east-1"
   aws sts get-caller-identity     # Arn має містити assumed-role/voclabs/...
   ```
4. **Пам'ятайте про термін дії.** Креденшели діють, лише поки триває сесія
   (кілька годин). Після **Start Lab** у новій сесії повторіть крок 2. Інстанси
   між сесіями зупиняються.

### Мережа з milestone1 в `us-east-1` (один раз)
Стек застосунку читає VPC з CloudFormation-стека `milestone1-network`, тому
цей стек має існувати в `us-east-1`:
```powershell
cd ..   # корінь репозиторію
aws cloudformation deploy --template-file milestone1/as/t.yaml --stack-name milestone1-network
aws cloudformation describe-stacks --stack-name milestone1-network --query "Stacks[0].Outputs"
```
Очікуються виходи `VpcId`, `PublicSubnetId` і `PrivateSubnetId`.

### Бакет для стану Terraform (один раз)
Профіль `academy` має бути ввімкнений у цьому вікні.
```powershell
cd milestone2\infra\bootstrap
.\bootstrap.ps1 -Owner kate-yefimova
```
Скрипт виконує кілька дій:
- створює бакет `kv-m2-tfstate-<account-id>`, а якщо він уже є, використовує існуючий;
- вмикає версіонування та шифрування;
- блокує публічний доступ;
- записує `..\backend.hcl`.

Це саме скрипт, а не Terraform. У sandbox ролі `voclabs` заборонено
`s3:GetBucketObjectLockConfiguration`, а Terraform-ресурс `aws_s3_bucket`
робить цей виклик при кожному apply і refresh. Самому S3-backend для стану
цей виклик не потрібен.

> Якщо PowerShell не дає запустити скрипт («running scripts is disabled»),
> запустіть так:
> `powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -Owner kate-yefimova`

---

## Пункт 5: IaC в AWS Academy
```powershell
cd milestone2\infra
Copy-Item terraform.tfvars.example terraform.tfvars
(Invoke-RestMethod https://checkip.amazonaws.com).Trim()   # ваш IP для client_cidrs
```
Заповніть файли:
- **`terraform.tfvars`:** `owner`, `client_cidrs = ["<ваш IP>/32"]`, і
  `key_name = "vockey"`, якщо потрібен SSH.
- **`backend.hcl`:** його вже створив `bootstrap.ps1`, змінювати нічого не треба.

Потім:
```powershell
terraform init -backend-config=backend.hcl
terraform validate
terraform plan        # очікується: 11 to add
terraform apply
```
Інстансам потрібно 2–3 хвилини, щоб встановити Python і пакети. Потім:
```powershell
$U = terraform output -raw coordinator_url
Invoke-RestMethod "$U/health"       # mode: sharded, shards: 3
Invoke-RestMethod "$U/shards"       # 3 шарди, status: up
..\.venv\Scripts\python.exe ..\scripts\smoke_test.py $U --shards 3    # SMOKE TEST PASSED
```

**Що ще перевірити для пункту 5:**
- **Ізоляція шардів.** Шарди мають бути недоступні з інтернету: запит до
  публічного IP шарда має завершитись таймаутом.
  ```powershell
  $ip = aws ec2 describe-instances --filters "Name=tag:Name,Values=kv-m2-shard-1" "Name=instance-state-name,Values=running" --query "Reservations[0].Instances[0].PublicIpAddress" --output text
  Invoke-RestMethod "http://${ip}:8000/health" -TimeoutSec 5   # має впасти з таймаутом
  ```
- **Мережу не змінено.** У консолі AWS (EC2 → Instances) видно `kv-m2-coordinator`
  і `kv-m2-shard-1..3` у `capstone-vpc`. Стек застосунку створює лише інстанси та
  security groups.
- **Деплой застосунку через IaC.** Змініть будь-що в `.py` (наприклад, коментар у
  `coordinator.py`) і запустіть `terraform plan`. Інстанси мають бути позначені
  `must be replaced` через `user_data`.
- **Відтворюваність.** Виконайте `terraform destroy`, потім `terraform apply` і
  засічіть час.

> Після рестарту лабораторної сесії інстанси запускаються знову, але з новим
> публічним IP і порожньою пам'яттю. Шарди самі перереєструються в
> координаторі. Новий URL отримаєте так:
> `terraform apply -refresh-only`, потім `terraform output coordinator_url`.

---

## Пункт 6: CI/CD
1. **Налаштуйте GitHub.** У репозиторії відкрийте **Settings → Secrets and variables → Actions**.
   - **Secrets:** `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
     `AWS_SESSION_TOKEN` (з AWS Details поточної сесії).
   - **Variables:**

     | Name | Значення |
     |---|---|
     | `TF_STATE_BUCKET` | `<state_bucket>` |
     | `TF_OWNER` | `<ваше-ім'я>` |
     | `AWS_REGION` | `us-east-1` |
     | `CLIENT_CIDRS` | `["<ваш IP>/32"]` |
   - **Необов'язково:** у **Settings → Environments** створіть `aws` і додайте
     *Required reviewers*. Тоді кожен деплой чекатиме вашого підтвердження.
2. **Push у `main`.** Закомітьте й запуште зміни в `milestone2/`. У вкладці
   **Actions** має пройти run `milestone2`: `test` → `validate` → `deploy`
   (plan → apply → smoke test). У summary run видно план і `SMOKE TEST PASSED`.
3. **Pull request.** Створіть гілку, змініть щось у `milestone2/` і відкрийте PR.
   Мають пройти `test`, `validate` і `plan`, а deploy не запускається. У summary
   видно, що зміниться.
4. **Деплой застосунку.** Змініть `.py` і змерджте. У плані deploy-джоби
   інстанси будуть `replace`, а після деплою smoke-тест має знову пройти.
5. **Ручні запуски.** **Actions → milestone2 → Run workflow**:
   - `action=destroy` видаляє все;
   - `action=deploy` піднімає все знову.
6. **Спільний стан.** Після запуску CI локальний `terraform plan` має показувати
   `No changes`, бо CI і ноутбук ділять один стан у S3.

> **На кожній новій лабораторній сесії оновлюйте три AWS-секрети.** Інакше CI
> впаде на `configure-aws-credentials` або `terraform init` з `ExpiredToken`.

---

## Пункт 7: YCSB в AWS
YCSB-клієнт має працювати всередині VPC. Якщо запускати його з ноутбука,
бенчмарк вимірюватиме затримку інтернету до `us-east-1`, а не сховище.

Порядок важливий: **спершу 1 шард, потім 3**. Нові шарди самі реєструються
в координаторі, і дані перерозподіляються. Якщо ж зменшити `shard_count`,
Terraform знищить шарди, координатор про це не дізнається, і на ключах тих
шардів почнуться 503.

1. **Створіть кластер з одним шардом і bench-інстанс.** Bench працює на
   `t3.small`, тож клієнт не стане вузьким місцем:
   ```powershell
   cd milestone2\infra
   terraform apply -var bench_client=true -var key_name=vockey -var shard_count=1
   $B = terraform output -raw bench_public_ip
   cd ..
   ```
2. **Завантажте ключ і зберіть клієнт.** Ключ: **AWS Details → Download PEM**
   (`labsuser.pem`). Обмежте права на нього, інакше OpenSSH відмовиться його
   використовувати. Потім зберіть jar:
   ```powershell
   $K = "$HOME\Downloads\labsuser.pem"
   icacls $K /inheritance:r /grant:r "$($env:USERNAME):R"
   cd bench; mvn -q package; cd ..
   scp -i $K -r bench ec2-user@${B}:~/
   ```
3. **Запустіть бенчмарк на 1 шарді.** Координатор має приватну адресу 10.100.1.10:
   ```powershell
   ssh -i $K ec2-user@$B "python3.11 bench/run.py --url http://10.100.1.10:8000 --label aws-1-shard"
   scp -i $K -r ec2-user@${B}:~/bench/results/aws-1-shard bench/results/
   ```
4. **Збільште кластер до 3 шардів і повторіть:**
   ```powershell
   cd infra; terraform apply -var bench_client=true -var key_name=vockey -var shard_count=3; cd ..
   ssh -i $K ec2-user@$B "curl -s http://10.100.1.10:8000/health"     # дочекайтесь shards: 3
   ssh -i $K ec2-user@$B "python3.11 bench/run.py --url http://10.100.1.10:8000 --label aws-3-shards"
   scp -i $K -r ec2-user@${B}:~/bench/results/aws-3-shards bench/results/
   ```
5. **Зберіть таблицю для звіту:**
   ```powershell
   .\.venv\Scripts\python.exe bench\report.py aws-1-shard aws-3-shards
   ```
   Додайте результат у `BENCHMARK.md`. Це baseline M2 для порівняння в M3 і M5.

---

## Прибирання після кожної сесії
```powershell
cd milestone2\infra
terraform destroy          # або Actions → Run workflow → destroy
```
Бакет зі станом лишається, бо в нього `prevent_destroy`. Мережевий стек
`milestone1-network` можна лишити: VPC без інстансів безкоштовна.
