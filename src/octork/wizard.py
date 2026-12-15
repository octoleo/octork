"""Interactive task and credential configuration. Only Run can dispatch."""

from . import actions
from .errors import OctorkError
from .github import validate_inputs
from .store import valid_name


def _read(label):
    answer = input(label + " ")
    if answer == ":q":
        raise OctorkError("Cancelled.")
    return answer


def _ask(label, default=None):
    prompt = f"{label} [{default}]" if default else label
    while True:
        answer = _read(prompt).strip() or default
        if answer:
            return answer
        print("Enter a value or use :q to cancel.")


def _confirm(question):
    return _read(f"{question} [y/N]").strip().lower() in ("y", "yes")


def _choose(label, options, default=None):
    if not options:
        raise OctorkError(f"No options available for {label.lower()}.")
    print(f"\n{label}")
    for number, item in enumerate(options, 1):
        print(f"  {number}. {item}")
    while True:
        answer = _ask("Select a number", str(default) if default else None)
        if answer.isascii() and answer.isdigit() and len(answer) <= 9:
            if 1 <= int(answer) <= len(options):
                return int(answer) - 1
        print(f"Choose 1 to {len(options)}, or enter :q to cancel.")


def _new_name(label, used):
    while True:
        raw = _ask(label)
        try:
            name = valid_name(raw)
        except OctorkError as exc:
            print(exc)
            continue
        if name not in used:
            return name
        print("That name is already in use.")


def _add_token(store):
    name = _new_name("New token name", store.tokens())
    store.save_token(name, actions.token_prompt())
    print(f"Saved token {name} for reuse.")
    return name


def _token(store, current):
    names = store.tokens()
    if not names:
        print("Save a GitHub token before configuring your first task.")
        return _add_token(store)
    default = names.index(current) + 1 if current in names else None
    if current is None and len(names) == 1:
        default = 1
    choice = _choose("GitHub token", names + ["Add a new token"], default)
    return names[choice] if choice < len(names) else _add_token(store)


def tokens_menu(store):
    choices = ["List tokens and tasks", "Add", "Test", "Replace", "Remove", "Back"]
    while True:
        option = _choose("Manage tokens", choices)
        if option == 5:
            return
        if option == 0:
            actions.list_tokens(store)
        elif option == 1:
            _add_token(store)
        else:
            names = store.tokens()
            name = names[_choose("Token", names)]
            if option == 2:
                actions.check_token(store, name)
            elif option == 3:
                print("Tasks using this token:", ", ".join(store.users(name)) or "none")
                if _confirm(f"Replace token {name}?"):
                    store.save_token(name, actions.token_prompt(), replace=True)
            elif _confirm(f"Remove token {name}?"):
                store.remove_token(name)


def _repository(client, old):
    while True:
        owner = _ask("GitHub owner or organization", old.get("owner"))
        repo = _ask("Repository name", old.get("repo"))
        try:
            return owner, repo, client.default_branch(owner, repo)
        except OctorkError as exc:
            print(exc)
            if not _confirm("Try another repository?"):
                raise OctorkError("Task unchanged.") from None


def _workflow(client, owner, repo, ref, previous):
    workflows = client.workflows(owner, repo)
    if not any(w["state"] == "active" for w in workflows):
        raise OctorkError("No active workflows found in that repository.")
    labels, default = [], None
    for entry in workflows:
        path = entry["path"]
        labels.append(f"{entry['name']!r} ({path!r}, {entry['state']!r})")
        if previous and path == f".github/workflows/{previous}":
            default = len(labels)
    while True:
        selected = workflows[_choose("Workflow", labels, default)]
        if selected["state"] != "active":
            print("This workflow is disabled or inactive. Select an active one.")
            continue
        filename = selected["path"].rsplit("/", 1)[-1]
        try:
            return filename, client.schema(owner, repo, filename, ref)
        except OctorkError as exc:
            print(f"{exc} Select another workflow or enter :q to cancel.")


def _inputs(schema, previous):
    if schema:
        print("Workflow inputs are saved with the task. Do not enter secrets.")
        print("Return keeps a saved value or uses the workflow default. "
              "Enter :clear to remove an override or :empty for an empty string.")
    supplied = {}
    for name, spec in schema.items():
        kind = spec.get("type", "string")
        label = f"{name} ({kind}, {'required' if spec.get('required') else 'optional'})"
        if spec.get("description"):
            print(repr(spec["description"]))
        if kind == "choice":
            print("Choices:", ", ".join(map(repr, spec["options"])))
        if kind == "boolean":
            print("Enter true or false.")
        if name in previous:
            label += " [saved]"
        elif "default" in spec:
            label += f" [default {spec['default']!r}]"
        while True:
            raw = _read(label)
            value = {}
            if not raw and name in previous:
                value[name] = previous[name]
            elif raw and raw != ":clear":
                value[name] = "" if raw == ":empty" else raw
            try:
                supplied.update(validate_inputs({name: spec}, value))
                break
            except OctorkError as exc:
                print(exc)
    return supplied


def _select_task(store):
    names = store.tasks()
    if not names:
        raise OctorkError("Create a task first.")
    return names[_choose("Task", names)]


def configure(store, name=None, *, edit=False):
    print("Configure a GitHub task. Enter :q to cancel.")
    if name is None:
        name = _select_task(store) if edit else _new_name("Task name", store.tasks())
    valid_name(name)
    if not edit and name in store.tasks():
        raise OctorkError(f"Task {name} already exists. Use edit to change it.")
    old = store.task(name) if edit else {}
    token = _token(store, old.get("token"))
    client = actions.provider(store, token)
    owner, repo, default = _repository(client, old)
    same_repo = (owner, repo) == (old.get("owner"), old.get("repo"))
    ref = _ask("Branch or tag", old["ref"] if same_repo else default)
    previous = old.get("workflow") if same_repo else None
    filename, schema = _workflow(client, owner, repo, ref, previous)
    # Never forward saved values into a different workflow when editing.
    same_target = same_repo and filename == old["workflow"] and ref == old["ref"]
    inputs = _inputs(schema, old["inputs"] if same_target else {})
    task = actions.validate_task(store, {
        "provider": "github", "owner": owner, "repo": repo, "workflow": filename,
        "ref": ref, "token": token, "inputs": inputs,
    })
    print(f"\n{name} → {owner}/{repo} · {filename!r} · {ref!r} · token {token}")
    if inputs:
        print("Overrides:", ", ".join(inputs))
    if _confirm("Save this task?"):
        store.save_task(name, task, replace=edit)
        actions.instructions(name)
    else:
        print("Task unchanged.")


def menu(store):
    print("Octork · GitHub workflow tasks\nEnter :q to cancel a prompt.")
    choices = ["Create a task", "Edit a task", "Delete a task", "List tasks",
               "Test a task (dry run)", "Run a task", "Manage tokens",
               "Show OctoSerat setup", "Show last run", "Exit"]
    while True:
        choice = _choose("Tasks", choices)
        try:
            if choice == 9:
                return
            if choice in (0, 1):
                configure(store, edit=choice == 1)
                return
            if choice == 3:
                actions.list_tasks(store)
            elif choice == 6:
                tokens_menu(store)
            else:
                name = _select_task(store)
                if choice == 2:
                    if _confirm(f"Delete task {name}?"):
                        store.remove_task(name)
                elif choice == 4:
                    actions.run(store, name, dry_run=True)
                elif choice == 5:
                    actions.show(store, name)
                    if _confirm(f"Trigger {name} on GitHub now?"):
                        actions.run(store, name)
                elif choice == 7:
                    actions.instructions(name)
                elif choice == 8:
                    actions.status(store, name)
        except OctorkError as exc:
            print(exc)
