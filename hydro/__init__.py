"""Toshqin (package `hydro`) — Sentinel-1 change-detection flood mapping and exposure analysis.

Pipeline stages (each module is independently testable):

    io          load and validate the official data pack
    sar         speckle filtering (Lee) in linear power
    flood       directional change rule, masks, minimum mapping unit
    vectorize   flood mask -> polygons
    exposure    cropland and road exposure
    validate    development / validation point diagnostics
    baselines   simpler reference methods for comparison
    sensitivity threshold / filter / MMU sensitivity (development points only)
    priority    ranked inspection locations
    report      summary tables in the official template format
    webexport   web-ready layers for the dashboard
    live        in-memory engine for live what-if queries
"""

__version__ = "1.0.0"
