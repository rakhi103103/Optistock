def mae(actual, predicted):
    return (actual - predicted).abs().mean()


def wape(actual, predicted):
    return (actual - predicted).abs().sum() / actual.sum() * 100