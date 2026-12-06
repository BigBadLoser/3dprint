"""Airflow through part-cooling ducts.

The fluid is the air inside the duct and around the nozzle, down to the bed:
the negative of the toolhead's solid parts inside a box. `domain` finds it on a
voxel grid (robust against CAD defects) and finds the fan outlets and duct
outlets; `mesh` turns it into a solver mesh; `foam` writes an OpenFOAM case;
`fans` holds fan curves and the operating point; `post` turns a solved field
into the numbers worth comparing between two duct designs.
"""
