$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
strata serve --profile "C:\Users\Utente\AppData\Local\Strata\install\strata-qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated.json"
