# Resource capacity and levelling

See how people, crews and equipment are booked across projects, where two projects want the same resource, and try a levelled plan before changing any date.

Open **Cost Control & Risk**, **Capacity Planning** (`/portfolio/capacity`, Advanced mode).

## Read the grid

- Switch between **Named resources** and **Demand by trade**, and between **Weeks** and **Months**.
- **Over-allocated** resources and those marked **Conflict** need attention. **Shared** resources are not tied to one project.
- You see the projects you have access to. Load from other projects still counts, without their names.
- The grid shows at most 200 resources, conflicts first, and says how many there are in total.

## Level resources

1. Press **Level resources**, set **Maximum delay, days** and, if projects compete, order them under **Which project goes first**. A project higher in the list gets the resource first.
2. Read the preview: **Changes** (old and new dates, delay, reason), **Resources** (load before and after) and **Not resolved**. Nothing has moved yet.
3. Press **Save as scenario** to keep it, or **Apply** to write the new dates.
4. Under **Saved scenarios** you can apply later or **Undo**. Applying is refused if the plan changed since the preview, and undo is refused if the moved activities were edited after.

## Who can do what

Viewers can preview. Editors and above save scenarios. Applying and undoing also need the right to edit the schedules of every affected project. Only active projects are moved.

Check the preview with the site team before applying: the calculation knows capacities and dependencies, not site conditions.
