# Signed Mac and Windows apps

Every release builds two downloads in addition to the source tarball:

| Download | What it is |
|---|---|
| `InfiniteBuild-X.Y.Z.dmg` | Drag **InfiniteBuild** to Applications. The first time you open it, it sets everything up. After that it opens the menu-bar app. |
| `InfiniteBuild-Setup-X.Y.Z.exe` | A per-user installer, so no admin rights. It adds InfiniteBuild to the Start menu and puts the `infinitebuild` command in your terminal. |

Both contain only a small launcher and the same `install.sh` / `install.ps1` that the README shows. The app itself is downloaded on first run, and only if its SHA256 matches. Its signed build provenance is also checked when the GitHub CLI is installed.

The workflow builds the apps on every release, but **a release attaches them only when they are signed**. An unsigned Mac app is blocked by Gatekeeper ("can't be opened"), and an unsigned Windows installer gets a SmartScreen warning. Unsigned test builds are kept as workflow artifacts under Actions → Apps.

## What the maintainer needs (once)

### macOS: Apple Developer Program, $99/year

1. Join the program at developer.apple.com, as an individual or an organisation.
2. Create a **Developer ID Application** certificate (Certificates → +).
3. Export it from Keychain Access as a `.p12` with a password.
4. Create an **App Store Connect API key** with the Developer role (Users and Access → Integrations). Download the `.p8` file, and note its Key ID and Issuer ID.
5. Add these repository secrets:

   | Secret | Value |
   |---|---|
   | `MAC_CERT_P12_BASE64` | `base64 -i cert.p12` |
   | `MAC_CERT_PASSWORD` | the `.p12` password |
   | `MAC_NOTARY_KEY_BASE64` | `base64 -i AuthKey_XXXX.p8` |
   | `MAC_NOTARY_KEY_ID` | the Key ID |
   | `MAC_NOTARY_ISSUER` | the Issuer ID |

The build signs the app with the hardened runtime, notarizes the `.dmg` with Apple, and staples the ticket to it. It then checks the result with `spctl`. The release attaches the `.dmg` only when notarization succeeded.

### Windows: pick one

- **Azure Trusted Signing** costs about $10/month, and Microsoft verifies your identity.
  - Create a Trusted Signing account and a certificate profile.
  - Create an app registration with the "Trusted Signing Certificate Profile Signer" role.
  - Add repository secrets `AZURE_TENANT_ID`, `AZURE_CLIENT_ID` and `AZURE_CLIENT_SECRET`.
  - Add repository variables `WIN_SIGNING_ACCOUNT`, `WIN_SIGNING_PROFILE` and `WIN_SIGNING_ENDPOINT` (for example `https://weu.codesigning.azure.net/`).
- **SignPath Foundation** is free for open-source projects. Apply at signpath.org. Signing then runs through their GitHub action instead of the Azure step in `.github/workflows/apps.yml`.

Code-signing certificates bought from a certificate authority now live on hardware tokens. They can't be exported to CI, which is why the workflow uses a cloud signing service.

Once Windows signing works, the installer can also go to **winget** (`microsoft/winget-pkgs`), which expects a signed installer.

## Test a build without releasing

Actions → **Apps** → Run workflow → enter a version. The `.dmg` and `.exe` appear as artifacts of the run.
