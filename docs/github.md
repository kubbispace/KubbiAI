# Connecting GitHub

KubbiAI reaches GitHub through one GitHub App: it reads repositories, clones them into task workspaces
with a short-lived token, and opens pull requests. People sign in to GitHub through the same App, so
the platform knows who they are on GitHub.

Everything below happens on **Integrations** in the platform. Nobody copies a private key.

## 1. Create the App (admin, once)

The admin chooses a name and who owns the App, then presses **Create on GitHub**. KubbiAI uses
GitHub's [manifest flow](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest):

1. The browser posts the App's manifest to GitHub: the permissions, the events, and the addresses
   back to this platform.
2. On GitHub, the admin confirms the creation.
3. GitHub sends the browser back with a one-time code. The platform exchanges that code for the
   App's id, private key, webhook secret and OAuth client secret.
4. The platform stores the key and secrets encrypted in its database. It starts using them at once,
   on every replica.

| Owner | When |
|---|---|
| **My personal account** | A person or a small team without a GitHub organization. |
| **An organization I own** | A company. The admin must be an owner of that organization on GitHub. |

**Public** decides who can install the App. A private App installs only on the account that owns
it. A public App installs on any account, so people install it on their own personal accounts.

The state of the flow is single-use. It is tied to the admin's session and origin, so another person
cannot finish the admin's creation.

The App asks for these permissions:

| Permission | Access | Why |
|---|---|---|
| Contents | write | Clone, and push the agent's branch |
| Pull requests | write | Open and update pull requests |
| Checks, commit statuses, actions | read | Read the CI of a pull request |
| Metadata | read | List repositories |
| Members | read | Sync an organization's teams (organizations only) |

On a personal account, GitHub grants no Members permission. Tokens ask only for what the
installation granted.

**Webhooks** are turned on only when the platform has a public HTTPS address. A local platform
(`localhost`, `.test`, `.local`) creates the App without them. The periodic sync then keeps
installations and repositories current.

**A server configuration still wins.** When Helm or the environment sets `platform_github_app_id`
with its key and webhook secret files, the platform uses that App. **Create on GitHub** is then
hidden.

## 2. Install it

| Who | Where |
|---|---|
| Admin | Any account the App can be installed on: an organization, or a personal account. |
| Anyone else | Only their own personal account, after connecting their GitHub. A private App also requires that they own it. |

After installing, GitHub returns to `/kubbi/platform/github/setup`. The platform checks the
installation with the App's own credentials, so it does not trust only what the browser says.
Then it syncs:

- **An organization**: its repositories, its teams and each team's repositories.
- **A personal account**: its repositories. It has no teams.

## 3. Connect your GitHub (each person)

**Connect GitHub** signs the person in with the App's OAuth client. The platform keeps the person's
GitHub login, which is used for:

- the commits and pull requests the agent opens on the person's behalf;
- deciding which installations are theirs (section 2);
- deciding which repositories they may link to a team (section 4).

## 4. Link repositories to a team

A team's products can only use the team's repositories. They come from two places:

| Source | How | Who changes it |
|---|---|---|
| **GitHub** | An organization team synced from GitHub brings its own team repositories. | GitHub. Each sync rewrites them. |
| **Linked here** | **Link repository** on the team's card, in **Products › Teams**. | The team's tech lead or an admin. Syncs keep these links. |

Who may link what:

- **An admin** links any repository the App reaches, from any installation.
- **A tech lead** links the repositories of an installation on their own personal account. This
  requires their GitHub to be connected, and the account to match their login. An organization's
  repositories reach a team through GitHub's teams, or through an admin.

Only links made here can be removed here. GitHub's team repositories change on GitHub.

Every creation, installation, link and unlink is written to the audit log.
