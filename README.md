# UCNCloud VMID-register

Version 1.0.0 · Python/Django · PostgreSQL · OpenID Connect

**Project summary (English):** A self-service VMID registry for Proxmox VE with structured nine-digit IDs, teacher-managed classes and groups, PostgreSQL, OpenID Connect, API availability checks, and Docker Compose deployment.

**Installation:** [Selvhostet Keycloak](#selvhostet-keycloak-anbefalet-uden-entra-id) · [install-keycloak.sh](install-keycloak.sh) · [Interaktiv Ubuntu 26.04 LTS-installation](#automatisk-installation-på-ubuntu-2604-lts) · [install.sh](install.sh) · [Fælles Nginx for flere apps](#fælles-nginx-reverse-proxy-til-flere-apps).

**Dokumentation:** [Teknisk dokumentation og installationsvejledning v1.2.0 (Word)](docs/UCNCloud_VMID_Teknisk_Dokumentation_og_Installationsvejledning_v1.2.0.docx).

**Forfatter:** Ib Helmer Nielsen. Kildekoden er omfattet af repositoryets eksisterende Apache 2.0-licens.

Projektet er udviklet til Ib Helmer Nielsens UCNCloud-miljø. Applikationen er et fælles webbaseret register for tildeling af VMID'er til undervisning og infrastruktur på ét Proxmox VE-cluster. UI'et er på dansk og tilpasser sig både desktop og mobile skærme.

## Funktioner

- Single sign-on via selvhostet Keycloak eller anden konfigurerbar OpenID Connect-udbyder (OIDC); automatisk lokal Keycloak-provisionering.
- Underviser: opret, navngiv og arkivér egne klasser, administrér grupper, del egne klasser med medundervisere, tildel VMID'er og redigér modtager/formål.
- Medunderviser: administrér grupper og tildelinger i delte klasser; klasseansvarlig/admin styrer deling, holdnavn og klassearkivering.
- Administrator: adgang til alle klasser, alle kategorier, reserverede grupper, tidligere importerede VMID'er og overførsel af klasseansvar.
- Automatisk næste ledige VMID, kontrolleret mod PostgreSQL og Proxmox API.
- Tildelingshistorik med aktør og tidspunkt. Søgning, statusfilter og paginering.
- Reservation, verifikation af oprettet VM/CT (ID, navn, QEMU/LXC) og afslutning.
- Beskyttelse mod samtidige reservationer i samme PostgreSQL-register, unik VMID-nøgle og databasekontrol af nummerets opbygning.
- Import af eksisterende reservationer fra det tidligere SQLite-baserede CLI-register som permanente VMID-undtagelser.

**Afgrænsning:** Applikationen reserverer VMID'er i PostgreSQL og anvender kun læseadgang til Proxmox. Den opretter, kloner, starter, stopper, flytter eller sletter ikke VM'er. En reservation er ikke en lås i Proxmox. Alle, der opretter VM'er i dette nummersystem, bør følge samme register og kontrollere ID'et igen ved oprettelsen. Studenternes Proxmox-brugerrettigheder og adgang til VM'er administreres fortsat separat, fx via Proxmox ACL/pools.

## Nummereringsstandard

Den tidligere aftalte standard v1.1 videreføres: **YYUUHGGNN** (9 cifre).

| Del | Cifre | Betydning |
|---|---:|---|
| YY | 2 | Kalenderår for oprettelse (2026 → 26) |
| UU | 2 | Uddannelse eller område |
| H | 1 | Klassenummer 1–9, eller 0 for ikke-klasser |
| GG | 2 | Gruppe: 00 fælles, 01–89 studerende, 90–98 reserveret, 99 underviser |
| NN | 2 | Løbenummer 01–99, næste ledige vælges automatisk |

Eksempel: `261120301` = 2026, Cyber (11), klasse 2, gruppe 03, VM 01. PSU softwareudvikling er kode 15, fx `261510301` = 2026, PSU, klasse 1, gruppe 03, VM 01.

| Kode | Område | Kode | Område |
|---|---|---|---|
| 00 | SYSTEM | 15 | PSU – Softwareudvikling |
| 01 | TEMPLATE | 20 | FOU |
| 02 | MGMT | 21 | AI |
| 03 | MON | 30 | STAFF |
| 04 | SEC | 40 | LAB |
| 10 | ITT | 50 | EXT |
| 11 | CYB | 90 | TEST |
| 12 | DM | 91 | TEMP |
| 13 | PSI | 99 | OTHER |
| 14 | MMD | | |

For klasser (H = 1–9) oprettes grupper 00 og 99 automatisk. Ved H = 0 oprettes alene gruppe 00. Det er samme klasse-/år-/uddannelseskode for hver klasse i hele registeret. Klassenumre skal være unikke pr. kalenderår og uddannelse. En underviser kan oprette uddannelseskoder 10–15, mens administrator kan oprette alle kategorier og reserverede grupper. Nummerfelter kan ikke ændres efter oprettelse; holdbetegnelse og gruppenavn kan redigeres. Der bruges kun det aktuelle kalenderår ved nye reservationer. Ved årsskiftet skal klassen oprettes på ny med nyt årsnummer, så året fortsat afspejler VMID'ets reservations-/forventede oprettelsesår. Gamle tildelinger, inklusive afsluttede, genbruges ikke. Opret ressourcen i samme kalenderår; udskydes oprettelse til januar, afslut reservationen og reservér et nyt ID.

## Arkitektur

```text
Underviserens browser ── HTTPS ── Nginx/reverse proxy
                                    │ lokal HTTP
                                    ▼
                              Django / Gunicorn ◀── PostgreSQL
                                    │                  register + sessions
                                    ├── HTTPS ── OIDC-udbyder
                                    └── HTTPS ── Proxmox API (TCP 8006, GET)
```

Django 5.2, Authlib, Psycopg 3 og PostgreSQL 17 i Docker Compose. CSS og HTML leveres lokalt; ingen browser-CDN eller eksterne scripts. Der er ikke noget lokalt password-login. Produktionsindstillingerne kræver HTTPS, server-side sessions, CSRF, sikre cookie-flags og TLS-certifikatvalidering.

## Selvhostet Keycloak (anbefalet uden Entra ID)

`install-keycloak.sh` installerer Keycloak 26.8.4 i produktionsmodus med PostgreSQL 17 i et separat Docker Compose-projekt på Ubuntu Server 26.04 LTS. VMID og Keycloak anvender den samme host-Nginx med særskilte HTTPS-sites. Der kræves ikke en konto i UCN's Entra ID.

### Før installation

- Brug to forskellige DNS-navne til samme server, fx `sso.example.dk` og `vmid.example.dk`. DNS, IP, gateway og tids­synkronisering skal fungere på værten; navnene skal også kunne nås fra klienter og VMID-webcontaineren. Ved intern NAT kan split-DNS være nødvendigt.
- Startforslag til begge apps på samme VM: 4 vCPU, 8 GB RAM og 80 GB disk (ikke målt minimum). Dimensionér efter brug og øvrige apps.
- Tillad nødvendig adgang til Ubuntu-pakker, GitHub, Quay og Docker Hub; HTTPS TCP 443 fra tilladte klientnet. TCP 80 er nødvendig ved HTTP-01 med Let's Encrypt. Ingen automatisk ændring af DNS/firewall.
- Hav et betroet PEM-fullchain-certifikat og ukrypteret privat nøgle (evt. offentlig CA-fil) klar til hvert navn, eller vælg Let's Encrypt.
- Vælg et betroet IPv4-managementnet til Keycloaks administrationskonsol/API og master-realm. Standard er loopback (`127.0.0.1/32`), dvs. ingen fjernadgang til administration. Eksempelvis kan `192.168.241.0/24` anvendes, **hvis** det er det faktiske betroede managementnet, som Nginx ser. Brug ikke et helt studenternet. Ved NAT/VPN skal CIDR afspejle den faktiske klientkilde. Keycloak-installeren er beregnet til særskilt vært-Nginx uden en ekstra proxy foran.

### Installér Keycloak og derefter VMID

Kør fra en gennemgået GitHub-klon med alle støttefiler på serveren:

```bash
sudo apt update && sudo apt install -y git python3
git clone https://github.com/ibhelmer/vmid.git
cd vmid
less install-keycloak.sh
# Gennemgå også install.sh, deploy/add-nginx-app.sh og deploy/keycloak/.
sudo bash install-keycloak.sh
sudo bash install.sh
```

Keycloak-installeren spørger efter SSO-FQDN, lokal port (standard 8080), VMID-FQDN, realm (standard `ucncloud`), management-CIDR, navn/e-mail på Keycloak- og VMID-administrator og certifikatmetode. Den genererer separate tilfældige passwords og anvender en midlertidig bootstrap-servicekonto til automatisk provisionering:

| Objekt | Standard / konfiguration |
|---|---|
| Realm | `ucncloud`, ingen selvregistrering, brute-force-beskyttelse |
| OIDC-client | `ucncloud-vmid`, confidential web client |
| Issuer | `https://sso.example.dk/realms/ucncloud` |
| Redirect URI | `https://vmid.example.dk/auth/callback/` (eksakt, ingen wildcard) |
| Flow | Authorization Code + PKCE S256; ingen implicit, direct grants eller service account |
| Claim | `groups` i signeret ID-token; gruppenavne uden fuld sti |
| Undervisergruppe | `ucncloud-teachers` |
| VMID-administratorgruppe | `ucncloud-admins` |
| Keycloak-administrator | `kc-admin` (master-realm; separat fra applikationsbrugere) |
| Første VMID-administrator | `vmid-admin` (applikationsrealm; midlertidigt password) |

Den permanente Keycloak-administrator verificeres, og bootstrap-klienten fjernes inden den normale produktionsstart. Lokal HTTP-backend er kun bundet til `127.0.0.1:8080`; PostgreSQL og port 9000 publiceres ikke. Den nye Nginx-site begrænser administrationsendpoints til det valgte managementnet/loopback, overskriver proxyheaders og bevarer eksisterende sites. Realm-login for VMID kan fortsat nås over HTTPS. Keycloak har egne persistente data under Compose-projektet `ucncloud-keycloak`.

Ved VMID-installation skal det samme VMID-FQDN angives. Vælg **3 – lokal Keycloak** ved OIDC-spørgsmålet. Installeren indlæser den verificerede root-beskyttede profil `/opt/ucncloud-keycloak/vmid-oidc.json`: issuer, client-ID, client-secret, scopes og gruppeclaim. En eventuel privat Keycloak-CA overføres automatisk som del af en samlet system-/OIDC-CA-bundle. Ingen manuelle OIDC-secrets skal kopieres. VMID-installeren kontrollerer discovery og issuer fra webcontaineren. Browseren skal også stole på den anvendte CA. De øvrige netværks-, Proxmox- og TLS-spørgsmål besvares fortsat.

**Eksisterende installation:** Begge installere er til førstegangsinstallation. En eksisterende VMID-deployment overskrives ikke. Skal en tidligere OIDC-udbyder udskiftes, planlægges migration af eksisterende identiteter, da registeret identificerer brugere med issuer + subject. Tag backup og test klasseejerskab før ændringen.

### Brugere og drift

Vis kun startadgangskoder i en beskyttet root-session:

```bash
sudo cat /opt/ucncloud-keycloak/onboarding.json
```

Åbn `https://sso.example.dk/admin/` fra managementnettet med den permanente Keycloak-administrator. Vælg applikationsrealmet, og opret undervisere under Users. Sæt et midlertidigt password under Credentials og tildel brugeren `ucncloud-teachers` under Groups. Til VMID-administratorer bruges `ucncloud-admins`. Den automatisk oprettede VMID-administrator skal skifte password ved første login. Undgå duplikerede gruppenavne i undergrupper. Brug ikke Keycloaks master-admin som almindelig VMID-bruger. Konfigurér MFA (fx Configure OTP som required action), SMTP og recovery efter lokal politik. Konto uden en anerkendt gruppe skal afvises af VMID.

Flyt onboarding-oplysningerne sikkert til en godkendt password manager; fjern eller arkivér onboarding-filen sikkert efter adgangskontrol. Gem ikke `.env`, `bootstrap.env`, `provision-input.json`, `onboarding.json`, `vmid-oidc.json`, private nøgler, tokens eller databasebackups i Git eller almindelige logs.

```bash
sudo -i
cd /opt/ucncloud-keycloak
docker compose -p ucncloud-keycloak ps
docker compose -p ucncloud-keycloak logs --tail=100 keycloak
ISSUER=https://sso.example.dk/realms/ucncloud
curl -fsS "$ISSUER/.well-known/openid-configuration" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["issuer"])'
```

Den returnerede issuer skal matche den faktiske HTTPS-URL inklusive realm. Ved privat CA benyttes `curl --cacert <CA-fil>`, aldrig `-k`. Test klientlogin med admin, underviser og en konto uden rolle, og test adgangsbegrænsningen til Keycloak-admin fra de relevante net. DNS-/health-/discovery-checks er ikke bevis for vellykket browserlogin.

Tag backup af begge PostgreSQL-databaser hver for sig, inkl. de root-beskyttede runtime-konfigurationer og relevante certifikater; krypter og test restore uden for produktion. Eksempel (root-shell fra `/opt/ucncloud-keycloak`):

```bash
umask 077
docker compose -p ucncloud-keycloak exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "keycloak-backup-$(date +%F-%H%M%S).dump"
```

### Afbrudt installation og tests

Ved fejl beholdes data, konfiguration og den eventuelle midlertidige bootstrap-konfiguration til kontrolleret færdiggørelse; kun det nye Nginx-site deaktiveres om nødvendigt. Slet ikke databasevolumen, og genkør ikke fresh-install-scriptet. Undersøg den konkrete fejl og Compose-logs. Bevar `.env`, `provision-input.json`, `bootstrap.env` og onboarding/profile (hvis oprettet); ved uafsluttet provisionering skal administrator færdiggøre og verificere realm, bruger, client, mapper og permanent administration. Følg [Keycloak bootstrap/recovery](https://www.keycloak.org/server/bootstrap-admin-recovery). Fjern bootstrap-adgangen efter verifikation af permanent administrator. En eventuel `ready`-marker må først etableres manuelt, hvis provisioneringen er afsluttet og bootstrap-adgangen er fjernet, både onboarding og profil er verificeret, HTTPS-site er aktivt og issuer matcher discovery med valid TLS fra klient og VMID-netværk:

```bash
sudo install -m 0600 /dev/null /opt/ucncloud-keycloak/ready
```

Opret aldrig markeren som genvej ved ufuldstændig installation. Hvis oplysningerne ikke kan verificeres, gennemfør manuel recovery før VMID-installation. Se [Word-dokumentationen, afsnit 8](docs/UCNCloud_VMID_Teknisk_Dokumentation_og_Installationsvejledning_v1.2.0.docx).

```bash
bash tests/test-installer.sh
bash tests/test-nginx-app.sh
bash tests/test-keycloak-installer.sh
python3 tests/test-keycloak-provision.py
```

128 shell-checks (57 VMID, 36 proxy, 35 Keycloak) og 6 Python-enhedstests af simuleret Keycloak Admin REST API er bestået. Bash-syntaks er kontrolleret. Der er ikke udført en fuld live-installation med Ubuntu 26.04 LTS, Docker, Nginx, Keycloak eller UCN-systemerne. Prøvekør på en separat VM før produktion.

Officielle referencer: [Keycloak container](https://www.keycloak.org/server/containers), [reverse proxy](https://www.keycloak.org/server/reverseproxy) og [Admin REST API](https://www.keycloak.org/docs-api/latest/rest-api/index.html).

## Automatisk installation på Ubuntu 26.04 LTS

Det interaktive installationsscript [`install.sh`](install.sh) installerer hele webtjenesten på en Ubuntu Server 26.04 LTS-VM uden eksisterende VMID-deployment. En allerede installeret Nginx på samme vært genbruges; øvrige sites bevares. Scriptet benytter Ubuntus Docker-pakker (`docker.io`, `docker-compose-v2`) ved nyinstallation eller en eksisterende kompatibel Docker Engine med Compose v2. Det installerer PostgreSQL 17 og Django/Gunicorn som Docker-containere, Nginx på værten og efter eget valg Certbot. Database-migrationer, generering af statiske filer, serviceopstart og health checks håndteres automatisk. Installationsmappen er `/opt/ucncloud-vmid`; Compose-projektet hedder `ucncloud-vmid`.

### Forbered serveren

- Opret en Ubuntu Server 26.04 LTS-app-vært, fx 2 vCPU, 4 GB RAM og 50 GB disk til VMID alene. Dimensionér fælles værten efter alle apps. Operativsystemets IP, gateway og DNS skal være konfigureret på forhånd. Brug et DNS-navn, fx `vmid.example.dk` (udskift med det faktiske navn).
- Sørg for adgang til Ubuntu-pakker, GitHub, container registry/PyPI, den valgte OIDC-udbyder og Proxmox' HTTPS-API (typisk TCP 8006). Ubuntu-pakkerne i Universe skal være tilgængelige. DNS/clock sync skal fungere.
- Åbn TCP 443 fra de tilladte klientnet. TCP 80 er nødvendig for Let's Encrypt HTTP-01 og anvendes også til HTTP→HTTPS-redirect. Scriptet ændrer ikke firewall, DNS, statiske IP-adresser eller andre Nginx-sites. Det konfigurerer IPv4-lyttere; en eventuel offentlig AAAA-record kræver separat IPv6-konfiguration.
- Ved lokal Keycloak (valg 3) er OIDC-client og roller allerede oprettet automatisk som beskrevet ovenfor. Ved anden OIDC (valg 1/2): opret en OIDC confidential web client med authorization code flow, PKCE og den præcise redirect-URI `https://<dns-navn>/auth/callback/`. Gem client-ID og client-secret **værdi**. Vælg rolleclaim og værdier. Ved Microsoft Entra ID anbefales en tenant-specifik v2-issuer og app roles `VMID.Teacher` og `VMID.Admin` i ID-tokenets `roles`-array. Tildel de relevante konti rollerne. Generisk OIDC kan anvende andre konfigurerede værdier; se den manuelle vejledning nedenfor. OIDC-TLS skal være betroet fra webcontainerens CA-bundle. Lokal Keycloak (valg 3) importerer automatisk en eventuel privat CA.
- Opret den dedikerede **read-only** Proxmox API-token som beskrevet nedenfor under Proxmox API. Sørg for cluster-dækkende læseadgang, inkl. både bruger- og token-ACL ved privilege separation. Hav token-ID og secret klar. Hvis Proxmox har egen cluster-CA, kopiér kun den offentlige `/etc/pve/pve-root-ca.pem` til Ubuntu-serveren.
- Vælg TLS: **1)** eksisterende institutionscertifikat (PEM full-chain, ukrypteret privat nøgle, evt. offentlig CA-fil til verificering) eller **2)** Let's Encrypt (DNS-navnet skal være offentligt resolverbart og ACME HTTP-01 skal nå TCP 80 på værten). Ved institutionscertifikat sørger driften selv for fornyelse og efterfølgende Nginx-reload. Private nøgler og secrets må ikke lægges i Git.

### Start installationen

Download og gennemgå scriptet, før det køres med root-rettigheder:

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends curl ca-certificates
curl --fail --location --output install.sh https://raw.githubusercontent.com/ibhelmer/vmid/main/install.sh
less install.sh
sudo bash install.sh
```

Alternativt: klon repoet og kør `sudo bash install.sh` fra den klonede mappe. Scriptet kloner den aktuelle `main`-gren til den faste installationsmappe. Det er et installationsscript, ikke et versionslåst release- eller opdateringsværktøj. Brug `bash install.sh --help` for hjælp.

Scriptet spørger efter det offentlige DNS-navn, lokal webport (standard 8000), OIDC-udbyder (valg 3 til lokal Keycloak indlæser issuer, client-ID/secret, scopes og rolleclaim automatisk), Proxmox-URL/token-ID/secret og evt. offentlig CA-fil samt TLS-metode og nødvendige certifikatoplysninger. Ved Let's Encrypt spørger det også efter konto-mail og accept af vilkår. Der vises en opsummering før ændringerne foretages. PostgreSQL-bruger og database hedder begge `vmid`; adgangskode og Django SECRET_KEY genereres kryptografisk. Secrets indtastes skjult og ligger i den root-beskyttede `/opt/ucncloud-vmid/.env` (0600), ikke i repositoryet. Docker- og root-administratorer har fortsat privilegeret adgang til runtime-konfigurationen. På grund af Compose dotenv-formatet accepteres ikke enkeltanførselstegn, backslash eller kontroltegn i indtastede værdier.

Scriptet kontrollerer OIDC-discovery og issuer i webcontaineren, læser Proxmox-inventaret og afprøver det præcise VMID-availability-endpoint uden at oprette VM'er. Docker Compose venter på sund database/webtjeneste; derefter testes HTTPS med certifikatvalidering gennem den lokale Nginx. Applikationens HTTP-port bindes kun til loopback, og PostgreSQL har ingen publiceret port. Ved Let's Encrypt aktiveres certifikatfornyelsestimer og Nginx-reload-hook. Docker og Nginx aktiveres til opstart ved reboot.

### Efter installation

Åbn `https://<dns-navn>/` og test login som administrator/underviser samt afvisning af en konto uden rolle. Kontrollér en kendt VM i Proxmox-inventaret, reservation og de øvrige funktioner beskrevet under accepttest nedenfor. Health checks er ikke et bevis for korrekt OIDC client-secret, rolleclaims, komplet ACL-scope eller klient-DNS/firewall.

Status, logs og backup (kør i root-shell; adgang til installationsmappen er begrænset):

```bash
sudo -i
cd /opt/ucncloud-vmid
docker compose -p ucncloud-vmid ps
docker compose -p ucncloud-vmid logs --tail=100 web db
nginx -t
curl --fail --silent https://<dns-navn>/health/
# Følg desuden institutionens backup- og restore-procedure:
docker compose -p ucncloud-vmid exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > vmid-backup.dump
```

Brug `curl --cacert <CA-fil>` ved en privat, betroet institutions-CA; slå ikke TLS-validering fra. Opbevar DB-backup, `.env` og relevante certifikater/nøgler sikkert, krypteret og med adgangskontrol. Certbot-fornyelse kan afprøves med `sudo certbot renew --dry-run` ved Let's Encrypt. Planlæg almindelige OS-, container- og dependency-opdateringer samt backup- og restore-test før produktionsbrug.

### Hvis installationen afbrydes

Scriptet er **fresh-install-only**. Det afviser en eksisterende installationsmappe, Nginx-site eller Compose-projekt/databasevolume. Ved fejl bevares filer, konfiguration og PostgreSQL-data; den nye Nginx-site deaktiveres om nødvendigt. Slet aldrig volumen eller brug `docker compose down -v` som fejlsøgning. Når en installation er startet, skal den færdiggøres ved hjælp af den manuelle vejledning frem for at genkøre scriptet ukritisk.

1. Læs fejltrinnet i installationens output. Hvis applikationsmappen blev oprettet: `sudo -i`, `cd /opt/ucncloud-vmid`; kontrollér `.env` lokalt og kør `docker compose -p ucncloud-vmid config --quiet`. Del ikke ukrypterede secrets/logs.
2. Ved database-/appfejl: kontrollér `docker compose -p ucncloud-vmid ps` og logs; behold den oprindelige databaseadgangskode. En ændring af PostgreSQL-password i `.env` alene ændrer **ikke** adgangskoden i en eksisterende database.
3. Ved OIDC/Proxmox-fejl: ret de relevante indstillinger eller CA/ACL/DNS. Byg/start med `docker compose -p ucncloud-vmid up -d --build --wait --wait-timeout 240`. Kontrollér faktisk login og Proxmox-forbindelse.
4. Ved certifikat-/proxyfejl: skaf et gyldigt certifikat og færdiggør HTTPS ud fra `deploy/nginx.conf.example`. Kontrollér, at `/etc/nginx/sites-available/ucncloud-vmid.conf` indeholder den færdige TLS-konfiguration, ikke blot ACME challenge-konfigurationen. Aktivér kun korrekt site-symlink efter kontrol; kør `nginx -t` og reload Nginx. Ved eventuel Let's Encrypt-fejl følg Certbots driftvejledning, inklusive renewal-hook.
5. Undersøg eventuelle restfiler eller eksisterende Docker-ressourcer, og tag backup før en ny installation. En opgradering eller migration af eksisterende installation skal planlægges separat.

### Installerens tests

```bash
bash -n install.sh
bash -n tests/test-installer.sh
bash tests/test-installer.sh
```

Testene afprøver inputvalidering, dotenv-format, genereret Nginx-konfiguration, health responses og certifikat/nøgle med midlertidige syntetiske data. De kræver Bash og OpenSSL, men ikke root, Docker eller ekstern netværksadgang. 57 checks er gennemført i udviklingsmiljøet; en fuld installation på Ubuntu 26.04 LTS med de faktiske UCN-systemer er ikke afprøvet i dette miljø. Udfør en installations- og accepttest i en separat VM før produktion.

## Fælles Nginx reverse proxy til flere apps

VMID-installationen anvender host-Nginx med én sitekonfiguration pr. DNS-navn. Den samme Nginx kan betjene flere apps på samme IP via HTTPS (SNI og `server_name`), uden at de enkelte apps skal have egne offentlige porte eller en ekstra Nginx. Applikationerne skal være betroede og have separate Compose-projekter, lokale ports, netværk og volumener. Den fælles vært er ikke HA.

| DNS-navn (eksempel) | HTTPS | Lokal backend |
|---|---|---|
| sso.example.dk | APP-IP:443 | 127.0.0.1:8080 |
| vmid.example.dk | APP-IP:443 | 127.0.0.1:8000 |
| assess.example.dk | APP-IP:443 | 127.0.0.1:8001 |
| lab.example.dk | APP-IP:443 | 127.0.0.1:8002 |

Alle DNS-navne peger på den samme app-værts IP. Konfigurationen anvender IPv4; ved offentlig AAAA-record kræves tilsvarende IPv6-konfiguration. Brug hvert apps faktiske offentlige HTTPS-origin og separat login-/callback-konfiguration. Nginx er ikke i sig selv et SSO- eller adgangskontrolsystem.

### Tilføj en ekstra app

1. Installér og start den anden applikation med egen Compose-mappe og unikt projektnavn. Bind webporten til IPv4-loopback; publicér ikke databaseporten. Hvis dens container lytter på 8080, kan uddraget af dens Compose-fil se sådan ud:

   ```yaml
   services:
     web:
       # Behold appens eksisterende image/build og øvrige indstillinger.
       ports:
         - "127.0.0.1:8001:8080"
       restart: unless-stopped
   ```

2. Opret DNS-navnet og hav dets trusted certifikat/nøgle klar. Alternativt anvendes Let's Encrypt HTTP-01 med offentlig DNS og indgående TCP 80/443.
3. Kør den interaktive hjælper [`deploy/add-nginx-app.sh`](deploy/add-nginx-app.sh) i repositoryets opdaterede klon på værten:

   ```bash
   sudo -i
   cd /opt/ucncloud-vmid
   bash deploy/add-nginx-app.sh
   ```

   Hvis VMID allerede er installeret før hjælperen blev tilføjet, kan den køres fra en ny, separat, gennemgået GitHub-klon uden at opgradere VMID eller databasen:

   ```bash
   sudo -i
   git clone https://github.com/ibhelmer/vmid.git /root/vmid-proxy-tools
   cd /root/vmid-proxy-tools
   bash deploy/add-nginx-app.sh
   ```

4. Indtast FQDN, lokal backend-port (fx 8001), maksimal request body i MiB (20 som standard), proxy read timeout (120 sekunder) og TLS-metode. Hjælperen validerer loopback-listener, lokal HTTP, certifikat og konfigurationskonflikter, genererer `/etc/nginx/sites-available/app-<fqdn>.conf`, aktiverer site-symlink, kontrollerer at Nginx indlæser den nye site, og genindlæser Nginx. Den konfigurerer gængse proxy-headers og WebSocket-upgrade. Let's Encrypt bruger en separat ACME-webroot pr. FQDN og kendt/ny renewal-hook. En fejl deaktiverer kun den nyoprettede site; eksisterende apps og data bevares.
5. Kontrollér begge apps fra en klient:

   ```bash
   curl --fail https://vmid.example.dk/health/
   curl -I https://assess.example.dk/
   sudo nginx -t
   ```

   Udskift eksempeldomæner med de faktiske. Test korrekt routing, OIDC/callback (hvis relevant), uploads, cookies, CSRF, certifikater og eventuelle WebSocket-/streaming-funktioner. Hjælperen tester HTTPS-forbindelse og HTTP-status, ikke en vellykket app-login. En 2xx/3xx/4xx-status alene beviser ikke, at det er den rette app.

**Manuelt alternativ:** [`deploy/nginx-app.conf.example`](deploy/nginx-app.conf.example) kan kopieres til en ny, unik sitefil og tilpasses FQDN, backend-port, certifikatstier og map-variabel (unik for hvert site). Den forudsætter et eksisterende certifikat. Hvis Docker benytter NAT uden en synlig loopback-listener i `ss`, afviser hjælperen opsætning; kontrollér bindingen via Docker og anvend den manuelle fremgangsmåde. Sørg for, at den generiske app kun stoler på denne reverse proxy. Access-log er slået fra for generisk site for at undgå OAuth-query; tilpas sikker, redigeret logning, buffering og timeout efter appbehov. Ingen automatisk ændring af eksisterende default_server, firewall eller DNS.

**Tests:** `bash tests/test-installer.sh` (57 checks) og `bash tests/test-nginx-app.sh` (36 checks). Bash-syntaks, input, PEM-certifikat, sitegenerering, konfliktvalidering og simulerede backend-/Nginx-statuskontroller er afprøvet. Der er ikke udført fuld live-installation med Nginx, Docker og UCN's faktiske systemer. Gennemfør accepttest på separat VM.

Se den opdaterede [Word-vejledning, afsnit 10](docs/UCNCloud_VMID_Teknisk_Dokumentation_og_Installationsvejledning_v1.2.0.docx), samt [Nginx server names](https://nginx.org/en/docs/http/server_names.html) og [Certbot Webroot](https://eff-certbot.readthedocs.io/en/stable/using.html#webroot).

## Manuel installation på UCNCloud

Anbefalet: selvstændig Linux-VM (fx Ubuntu Server 26.04 LTS eller Debian), indledningsvis 2 vCPU, 4 GB RAM og 30–50 GB disk; kapacitetsforslag, ikke en målt minimumskravsspecifikation. Installér Docker Engine og Docker Compose v2 samt Nginx/reverse proxy efter organisationens retningslinjer. VM'en skal kunne nå Proxmox-managementnettet og OIDC-udbyderen. Browseren skal have adgang til applikationens HTTPS-adresse og OIDC-udbyderen. PostgreSQL publiceres ikke på en netværksport.

### 1. Hent projektet

```bash
git clone https://github.com/ibhelmer/vmid.git
cd vmid
cp .env.example .env
chmod 600 .env
python3 -c 'import secrets; print(secrets.token_urlsafe(64))'
```

Generér en unik hemmelighed til Django og en separat hemmelighed til PostgreSQL. Gem dem i .env med passende filrettigheder og institutionens procedure for hemmeligheder. Udskift alle REPLACE-værdier. Ingen hemmeligheder medfølger pakken.

### 2. Konfigurér OpenID Connect

Ved brug af automatisk lokal Keycloak anbefales installationsflowet ovenfor. Ved manuel konfiguration: opret en confidential/web client hos en betroet OIDC-udbyder, fx institutionens Entra ID, Keycloak eller Authentik, med:

- Authorization Code Flow + PKCE (S256).
- Eksakt redirect URI: `https://<VMID-FQDN>/auth/callback/`.
- Scope `openid profile email`, evt. ekstra provider-specifikke scopes.
- Et array-claim i det **signerede ID-token**, der angiver roller/gruppemedlemskab. Brug fx `groups` i Keycloak/Authentik (inkludér evt. gruppe-claim via token mapper), eller Entra app roles i claim `roles`. Brug om muligt dedikerede applikationsroller frem for generelle directory groups.
- Ingen wildcard redirect URI. Ingen implicit flow. OIDC-konfigurationen skal matche det konkrete issuer- og claim-format.

Eksempel (fiktive navne):

```dotenv
PUBLIC_BASE_URL=https://vmid.example.invalid
OIDC_ISSUER=https://sso.example.invalid/realms/ucn
OIDC_CLIENT_ID=ucncloud-vmid
OIDC_CLIENT_SECRET=<client-secret>
OIDC_SCOPES="openid profile email"
OIDC_GROUP_CLAIM=groups
OIDC_TEACHER_GROUP=ucncloud-teachers
OIDC_ADMIN_GROUP=ucncloud-admins
```

Issuer skal være identisk med `issuer` i providerens discovery-dokument (også eventuel afsluttende skråstreg). For Entra ID benyttes institutionens specifikke tenant-issuer (ikke common/organizations) og passende v2 OIDC-opsætning. Eksempel for app roles: `OIDC_GROUP_CLAIM=roles`, `OIDC_TEACHER_GROUP=VMID.Teacher`, `OIDC_ADMIN_GROUP=VMID.Admin`. Sæt disse værdier til de faktiske rolle-values i ID-tokenet. Gruppens visningsnavn eller gruppe-ID må ikke forveksles med værdien i claim. Login er fail-closed, hvis claim mangler, fx Entra group-overage, eller ikke indeholder præcis en konfigureret rolle. Administratorrollen har forrang ved medlemskab af begge.

Ved første vellykkede login oprettes underviserens profil automatisk ved issuer+subject, ikke e-mail. Der kan først vælges en medunderviser efter vedkommendes første login. ID-tokenets signatur/state/nonce valideres via Authlib; appen kontrollerer også issuer, audience og rollen. OIDC session og roller genvalideres ved nyt login; lokal app-session har en absolut levetid på to timer. Log ud afslutter den lokale session, ikke nødvendigvis den centrale IdP's SSO-session. Ved akut spærring skal driften også invalidere den lokale profil/session; se drift nedenfor.

### 3. Proxmox API-token

Brug en dedikeret identitet med cluster-dækkende læseadgang. Eksempel kørt som autoriseret administrator på en Proxmox-node:

```bash
pveum user add vmid-allocator@pve --comment "UCNCloud VMID register"
pveum acl modify / --users vmid-allocator@pve --roles PVEAuditor
pveum user token add vmid-allocator@pve registry --privsep 1
pveum acl modify / --tokens 'vmid-allocator@pve!registry' --roles PVEAuditor
```

Token-secret vises ved oprettelsen; indsæt den i .env uden at logge den eller gemme den i git. Tildel ikke VM.Allocate, ændrings- eller sletterettigheder. PVEAuditor giver bred læseadgang; tokenet skal kun opbevares server-side og adgangen begrænses til appens netværk. Kontrollér de effektive tilladelser hos både brugeren og det privilege-separated token. Kontrollér specifikt, at hele clusterets QEMU- og LXC-inventory er synligt.

```dotenv
PVE_URL=https://pve1.example.invalid:8006
PVE_TOKEN_ID=vmid-allocator@pve!registry
PVE_TOKEN_SECRET=<token-secret>
PVE_CA_FILE=/certs/pve-root-ca.pem
```

Anvend et DNS-navn, som matcher Proxmox-certifikatet. Hvis Proxmox bruger egen cluster-CA, kopiér den offentlige CA-certifikatfil `/etc/pve/pve-root-ca.pem` fra en betroet cluster-node til projektets `certs/pve-root-ca.pem` (ikke CA'ens private nøgle). Docker mountes read-only. Hvis serveren bruger offentligt betroet HTTPS-certifikat, kan PVE_CA_FILE være tom. Der er ingen mulighed for at slå certifikatvalidering fra i webapplikationen.

API:
- `GET /api2/json/cluster/resources?type=vm` – QEMU/LXC-inventory på hele clusteret.
- `GET /api2/json/cluster/nextid?vmid=<ni-cifret-ID>` – nøjagtig kontrol af kandidaten.

API-kald bruger begrænset timeout og afviser redirects. Fejl ved tilslutning, autentifikation, certifikat eller uventede API-svar stopper reservationen i stedet for at antage, at et ID er ledigt. Afprøv de konkrete API-svar i jeres version af Proxmox før idriftsættelse.

### 4. Start tjenesterne

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
docker compose logs -f web
curl --fail http://127.0.0.1:8000/health/
```

Forventet health-svar: `{"status":"ok"}`. Det kontrollerer web/database, ikke OIDC/Proxmox. Migration og statiske filer indlæses automatisk ved containerstart. Webporten bindes til loopback på Docker-hosten; løsningen skal ikke eksponeres som ubeskyttet HTTP-tjeneste.

Installér HTTPS-reverse proxy på **samme host**. Tilpas `deploy/nginx.conf.example` med konkret FQDN, certifikatstier og evt. webport. Nginx skal overskrive Host og X-Forwarded-Proto; kun den betroede proxy må have adgang til backend. Hent et gyldigt certifikat via institutionens PKI eller anden godkendt CA. Valider opsætningen med `nginx -t` og reload Nginx efter jeres driftsprocedure. Appens PUBLIC_BASE_URL skal være nøjagtig den offentlige HTTPS-origin. Konfigurer også DNS, firewall og evt. VPN. Eksemplet undertrykker access-logning af OIDC-callback querystring; gør det samme i andre proxier. 

### 5. Accepttest inden drift

1. Log på som administrator og underviser via faktiske OIDC-konti. Afvis en konto uden rolle.
2. Opret klasse, fx CYB-CSD-S26 med CYB, klasse 2; opret gruppe 03.
3. Reservér to forskellige VMID'er og verificér, at allerede eksisterende VM/CT-ID'er springes over.
4. Afbryd API-adgangen midlertidigt i et testmiljø, og verificér at ingen reservation gemmes under fejl.
5. Opret en test-VM med præcist det reserverede ID/navn/type og tryk Bekræft oprettelse. Prøv også forkert navn.
6. Bekræft to forskellige underviseres afgrænsning til egne/delte klasser; del en klasse og fjern delingen igen.
7. Test samtidig reservation, arkivering, afslutning (ingen genbrug) og backup/restore.
8. Gennemgå SSO-, privacy-, netværks- og sikkerhedsopsætning før produktion.

## Typisk arbejdsgang

1. Åbn Klasser og grupper, vælg Opret klasse, vælg år, uddannelse, klassenummer og holdbetegnelse.
2. Åbn klassen og opret de studerende projektgrupper.
3. Åbn gruppe 03, angiv modtager (fx Projektgruppe 03), formål, VM-navn og QEMU/KVM eller LXC.
4. Vælg Find og reservér VMID; næste ledige ID gemmes med underviser, tidspunkt og tilknyttet gruppe.
5. Kontrollér igen i Proxmox, opret VM/CT manuelt med præcist ID og forventet navn/type, og vælg Bekræft oprettelse.
6. Afslut tildelingen med en begrundelse, når den ikke længere bruges. ID beholdes permanent. Sletning af VM/CT er en separat handling i Proxmox.

Låse i PostgreSQL anvendes i fast rækkefølge: klasse → gruppe → tildeling. Algoritmen kontrollerer først det delte register og importerede ID'er, derefter clusterinventory og den præcise kandidat. Transaktionen opretter tildeling og historik atomisk, med unik VMID og idempotent formular-ID. Samtidige brugere på én database kan ikke få samme VMID. Eksterne oprettelser, separate databaser eller andre scripts uden om registret kan stadig medføre konflikter. Brug ét fælles register pr. cluster.

## Database

| Model | Indhold |
|---|---|
| Identity | OIDC issuer + subject, navn, e-mail, rolle, seneste login |
| Classroom | År, uddannelse, klassenummer, holdnavn, ansvarlig, arkiveret |
| Classroom.teachers | M:N-relation mellem klasse og medundervisere |
| ProjectGroup | Klasse, gruppenummer, gruppenavn, arkiveret |
| Allocation | VMID (PK), år/uddannelse/klasse/gruppe/løbenummer, modtager, tildelt af, navn, type, formål, status og tider |
| Event | Tildeling, handling, aktør, tidspunkt og detaljer |
| LegacyVMID | Tidligere reserverede ID'er, modtager, importtidspunkt og note |
| Session | Django server-side login-sessioner |

Nummerfelter og nøglekombinationer beskyttes desuden af unikke constraints og check constraints i PostgreSQL. Historikken kan ikke slettes via UI; den er ikke et eksternt tamper-proof revisionssystem. Klassens/gruppens ændringer gemmes som nuværende state; den særskilte Event-historik omfatter VMID-tildelinger.

### Flyt fra det tidligere SQLite CLI-register (valgfrit)

Sørg for, at den gamle CLI ikke længere anvendes til nye tildelinger. Kopiér den gamle database til `migration/registry.sqlite3`, så du bevarer originalen, og tag backup af den nye PostgreSQL-database. Importer **offline** med webtjenesten stoppet; ellers er der risiko for samtidige reservationer. Databasen skal være startet/migreret mindst én gang.

```bash
docker compose stop web
docker compose up -d db
docker compose run --rm --no-deps -v "$(pwd)/migration:/migration:ro" web \
  python manage.py import_legacy /migration/registry.sqlite3 --dry-run
docker compose run --rm --no-deps -v "$(pwd)/migration:/migration:ro" web \
  python manage.py import_legacy /migration/registry.sqlite3
docker compose up -d web
```

Den gamle database skal være læsbar for containerens ikke-root UID 10001. Der importeres VMID, modtager og tidligere status som permanent udelukkede VMID'er. Importen bygger ikke nye klasser, OIDC-brugere eller komplet historik, da det gamle CLI-register ikke har de nødvendige relationer. Administrator kan se disse ID'er under Tidligere VMID'er. Dry-run ændrer ikke databasen. Gentagen import springer allerede importerede rækker over. En konflikt med eksisterende webtildeling standser hele importen.

## Drift og sikkerhed

- Sikkerhedskopiér PostgreSQL regelmæssigt og kontrollér restore i isoleret miljø. Bevar backups krypteret med adgangskontrol.
- Eksempel på database-backup (køretidspunkt, kryptering og retention efter lokal politik):
  ```bash
  umask 077
  docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > vmid-backup.dump
  ```
  Restore foretages kun til en isoleret/ny database først med pg_restore. Backup også .env (hemmelighedshåndtering), relevant CA og proxykonfiguration under sikre forhold.
- Kør periodisk `docker compose exec web python manage.py clearsessions` for oprydning af udløbne sessioner.
- Ved akut adgangstilbagekaldelse: fjern rolle hos OIDC-udbyderen. Som autoriseret drift kan lokal profil også straks sættes til `denied` i Django shell via den verificerede issuer/sub:
  ```bash
  docker compose exec web python manage.py shell
  ```
  ```python
  from registry.models import Identity
  Identity.objects.filter(issuer="VERIFIED_ISSUER", subject="VERIFIED_SUBJECT").update(role="denied")
  ```
  Appens middleware afviser efterfølgende requests. Ved næste login genudledes rollen fra ID-tokenets aktuelle claims. Fjern derfor altid upstream-rollen først.
- Afgræns rollen som administrator til få driftsansvarlige. Anvend MFA i OIDC-udbyderen.
- Gem kun nødvendige tildelingsoplysninger. Benyt gruppenummer eller pseudonym frem for CPR, private kontaktdata eller følsomme oplysninger i formålsfeltet. Afklar behandlingsgrundlag, retention, adgang og sletning af personoplysninger med institutionens dataansvarlige, også for historik og backup. Den nuværende løsning gemmer VMID-historik uden automatisk sletning.
- Monitorér databasebackups, diskplads, gunicorn, reverse proxy, certifikater og login/API-fejl. Opdater dependencies og container-images efter jeres patch- og testproces.
- Der er ingen automatiseret scanning/reconciliation i baggrunden. Proxmox-opslag sker ved reservation, kontrol eller bekræftelse i UI.

## Projektstruktur

```text
vmid/
  README.md                 installation og drift
  .env.example              eksempelfil – ingen rigtige credentials
  compose.yaml              web + PostgreSQL
  Dockerfile                Python/Gunicorn, ikke-root
  requirements.txt          Python-afhængigheder
  manage.py
  ucncloud/                 Django settings, OIDC-konfiguration, WSGI
  registry/
    models.py               datamodel og constraints
    migrations/             databaseversionering
    numbering.py            VMID-standard
    auth.py                 OIDC, roller og sessions
    proxmox.py              read-only Proxmox API-adapter
    services.py             låsning, reservation, adgang, historik
    forms.py, views.py      webworkflow
    templates/, static/     dansk, responsiv webgrænseflade
    management/commands/    import fra CLI SQLite
    tests.py                regressionstests
  deploy/                   opstart og Nginx-eksempel
  certs/                    placering af clusterets offentlige CA
```

## Test og kildehenvisninger

Ved levering: 29 af 29 tests bestået på PostgreSQL 16.2 (herunder 16 parallelle reservationer med 8 worker-tråde uden dubletter); 28 bestået og 1 PostgreSQL-specifik test sprunget over på SQLite. Django system check og migrationscheck bestået. Docker/Compose-deployment og rigtig browserlayoutkontrol blev ikke gennemført i testmiljøet; PostgreSQL 17 i Compose, rigtig IdP og Proxmox skal accepttestes hos UCN.

Lokale tests (ikke produktionsindstilling):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py test --settings=ucncloud.test_settings
```

SQLite-testkørslen springer PostgreSQL-låsetesten over. For PostgreSQL-test benyttes en **separat testserver** med ret til CREATE DATABASE og miljøvariabler TEST_PG_HOST, TEST_PG_PORT, TEST_PG_USER, TEST_PG_PASSWORD og TEST_PG_DB; kør den samme testkommando. Den opretter/fjerner test_vmid_registry. Undgå produktionsdatabasen. Testene bruger fiktive OIDC-claims og Proxmox-adaptere; de tester ikke de faktiske UCN-systemer. 

Referencer:
- Proxmox API: https://pve.proxmox.com/pve-docs/api-viewer/
- Proxmox bruger- og tokenadministration: https://pve.proxmox.com/pve-docs/pveum.1.html
- Django deployment: https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/
- Authlib Django client: https://docs.authlib.org/en/latest/client/django.html
- OpenID Connect: https://openid.net/specs/openid-connect-core-1_0.html

Kildekoden er leveret til videreudvikling og afprøvning. Løsningen er ikke en færdig godkendt UCN-produktionsinstallation; konkrete UCN OIDC-konfigurationer, DNS, certifikater, API-token og deployment skal verificeres af driften.
