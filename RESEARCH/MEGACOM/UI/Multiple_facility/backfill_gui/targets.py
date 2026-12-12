COMPANIES = {
    'C00063': ('P00047', 'P00056'),
    'C00075': ('P00073', 'P00075'),
    'C00088': ('R00012', 'R00047', 'R00048'),
    'C00110': ('P00067',),
    'C00118': ('P00076',),
    'C00136': ('P00118', 'P00125'),
    'C00153': ('P00105', 'R00013'),
    'P0082': ('P00090', 'P00122'),
    'P0328': ('P00085', 'P00094'),
    'P0351': ('P00111', 'P00112'),
}
DEVICES = tuple(d for ds in COMPANIES.values() for d in ds)

def pairs(company='ALL', device=None):
    result = [(c,d) for c,ds in COMPANIES.items() for d in ds
              if (company == 'ALL' or company == c) and (not device or device == d)]
    if not result:
        raise ValueError('Invalid company/device selection')
    return result
