"""The plugin's Processing Toolbox algorithms - section 11 of the spec.

Only the operations that are naturally parameter-driven and need no
interactive map click make sense as a batch/scriptable algorithm: creating
a network from scratch, and checking its topology. Everything that's
inherently about clicking a specific feature on the map (adding an
association, picking a trace's starting points, assigning a controller)
stays a dialog - see the README's "known limitations" for this phase.
"""
