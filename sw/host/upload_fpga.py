"""Install a user boot image on an already configured reloadable Nexys Video FPGA."""
from pathlib import Path
import sys


if __name__=="__main__":
    # Reuse the bench serial protocol. Uploads require neither Gazebo nor Vivado.
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"dv/flight/gazebo"))
    from firmware_upload import main
    main()
