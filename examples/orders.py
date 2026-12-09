import os

def total_order(prices, history=[]):
    try:
        history.append(sum(prices))
    except TypeError:
        pass
    return total
