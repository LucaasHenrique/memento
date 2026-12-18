# Management dashboard

## Connect to the hub

1. Start Memento with PostgreSQL and the authenticated HTTPS configuration.
   Configure a trusted TLS certificate, an OAuth issuer, and the hub's resource
   URL. Reach that authority over SSH forwarding or a private VPN.
   [Authenticated HTTPS deployment](authentication.md)
2. Have an operator assign your OAuth subject a role on each project you need.
   [Assign project permissions](authentication.md#assign-project-permissions)
3. Obtain a short-lived access token from your issuer with the `memento` scope
   and the exact configured MCP resource URL as its audience. Open
   `/dashboard` at the same HTTPS authority as `/mcp`, paste the access token,
   and select **Connect**.

The browser holds the token in page memory until you sign out or leave the
page. Reconnect with a fresh token when it expires. Data requests use the
same origin and check your current project grant on the server. The dashboard
routes are available in the authenticated HTTPS configuration.

## Browse project records

Select a project to open its timeline. The selector lists projects assigned to
your account and offers **More projects** when there is another page.

| View | Available controls |
| --- | --- |
| Timeline | Filter recent memory, checkpoint, and coordination activity by type. Messages are visible to the sender and recipient. |
| Memories | Search literal text in titles or content and filter by category. |
| Checkpoints | Open a checkpoint's Git state, work summary, pending items, and next steps. |
| Tasks | Filter by status and inspect assignments and lease deadlines. |
| Agents | See the last heartbeat. Agents appear active for up to two minutes after a heartbeat. Refresh to pick up new heartbeats. |

Use **Load more** to continue the current view and **Refresh** to reload
records and project metrics. Readers, writers, and admins can browse these
views. Agent task and checkpoint writes remain available through MCP with the
corresponding project role.

## Administer project data

- Project admins see counts for memories, checkpoints, tasks, agents, and
  allowed and denied authorization decisions.
- **Export JSON** downloads a page of the selected project's memories or
  checkpoints. Continue with **Export next page** until the export completes.
  Export includes the full selected resource, regardless of the current view
  filters. Keep downloaded JSON private.
- To delete a memory and its embeddings, select **Delete** on the memory and
  confirm the action in the dialog.

Automatic retention and backup procedures remain available through the
[administration guide](authentication.md#data-administration-and-rotation).
