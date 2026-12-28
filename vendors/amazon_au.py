from .amazon import Amazon


class AmazonAU(Amazon):
    name = "amazon_au"
    region = "au"
    base = "https://www.amazon.com.au"
    sets_postcode = True
    reuses_typed = False   # the AU laptop goes by keep_addresses only, as before
